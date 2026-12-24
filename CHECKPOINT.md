# OpenAlgo Work Checkpoint & Handover State

> **Last Updated:** 2026-12-24 09:02 IST  
> **Active Branch:** `update/openalgo-20261004` (at `c3bfbc5f4`, synced with `origin`)  
> **Status:** OpenAlgo `2.0.4.4` live on Oracle (`vikashiname.in`); BANKNIFTY V2.2.0 hardened to Dec 23 repo standards, empirical data updated through `2026-12-23`, Dec 2026 OOS verified, and Phase 2 (Dynamic VIX Delta + Event-Crush) tested & **rejected**. Ready for 1-lot BANKNIFTY PAPER mode telemetry.

---

## 📌 0. Latest Update (2026-12-22 to 2026-12-24)

### A. Live Platform & Strategy Commits (Dec 22–23)
- `1b4b93ae3` / `5b106428a` *(Dec 22)* — Upgraded OpenAlgo to upstream **`2.0.4.4`**; confirmed `https://vikashiname.in` (`80.225.215.33`) returns `HTTP 200` with matching bundle.
- `99900d287` *(Dec 22)* — `ichimoku_equity`: detect untracked own-strategy positions, fix boundary drift, add state-file diagnostics (`66/66` tests passed).
- `928a13039` *(Dec 23)* — Hardened MCX retries/timeouts, fixed NCC mode resolution & `15:45` IST market close, updated `nfo_9_26_ema_cross_alert` throttle & heartbeat (`pid`/`timestamp_epoch`).
- `d3b01b0f2` / `c3bfbc5f4` *(Dec 23)* — `ichimoku_mcx`: switched `GOLDM` → `GOLDTEN`, defaulted order qty mode to `LOTS` for Fyers, fetched `220d` daily candles for 1D HTF regime.
- **Only Open Live Position on Oracle (verified Dec 23):** `NIFTY_COVERED_CALL` (`NIFTY25JAN27` 3-leg trade: Long `65` FUT @ `25,779.10`, Short `65` `26800CE` @ `126.70`, Long `65` `24300PE` @ `83.20`).

### B. BANKNIFTY Data Refresh & Dec 2026 OOS Verification (Dec 24)
- **Downloaded:** `17/17` Dec 2026 NSE UDiFF bhavcopies (`2026-12-01` → `2026-12-23`, 0 errors).
- **Gap Fixed:** Options & futures parquets were previously frozen at `2026-09-04` (not Nov 30). Extracted all `73` archives after `2026-09-04` (`+219` futures rows, `+79,713` option rows):
  - `banknifty_futures_historical.parquet`: `5,811` rows (`2019-02-11` → `2026-12-23`)
  - `banknifty_options_historical.parquet`: `2,843,392` rows (`2019-02-11` → `2026-12-23`; `2,832,373` active quotes loaded)
  - `backtesting/oi/data/normalized/BANKNIFTY_continuous.parquet`: `1,227` rows (`2022-01-03` → `2026-12-23`)
  - `banknifty_covered_call/data/india_vix_historical.parquet`: `1,459` rows (`2021-01-04` → `2026-12-22`)
- **Updated Empirical Scorecard (`2022-01-03` → `2026-12-23`, aligned `min_entry_dte = 15` matching production `DEFAULT_MIN_ENTRY_DTE`):**
  - **V2.2.0 (Regime-Confirmed, `min_dte=15`):** **`₹287,182`** (`9,512 pts`), `34` campaigns (`58.8% WR`), **`2.48 PF`**, MaxDD **`₹102,200`**, Calmar **`2.81`**, OOS 2025–26 **`₹200,984`** *(at `min_dte=20`: `₹197,457.29`, `31` campaigns, `58.06% WR`, `2.07 PF`, `1.93 Calmar`; the `+₹89.7k` gap is driven by 1 rally: `2026-11-05` `+₹98,373`)*
  - **V2.1.0 (Baseline Unfiltered, `min_dte=15`):** `₹220,258` (`5,973 pts`), `61` campaigns (`52.5% WR`), `1.44 PF`, MaxDD `₹196,731`, Calmar `1.12` *(at `min_dte=20`: `₹80,932.58`, `50` campaigns, `1.18 PF`, `0.37 Calmar`)*
  - **Dec 2026 OOS Check:** V2.1.0 entered `2026-11-26` @ `64,000` (`+8.49%` above EMA40) and exited `2026-12-22` @ `63,000` for **`-₹28,974.04`** (all 4 quotes verified `EMPIRICAL`). V2.2.0 **stayed flat (`₹0` DD)** due to the `+3.5%` overextension cap.

### C. BANKNIFTY Phase 2 Research Verdict — **REJECTED / CLOSED (Dec 24)**
- Script: [backtesting/banknifty_covered_call/research_phase2_vix_and_events.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/research_phase2_vix_and_events.py)
- **Dynamic VIX / IV Rank Call Delta (`P2-A` / `P2-B`):** Rejected. Failed both inverted sanity check (`P2-C` also beat Base by `+₹12,833`) and fixed-delta benchmark (`Fixed 0.22 CE`: `₹213,548`, OOS `₹113,729`; `Fixed 0.25 CE`: `₹214,050`, PF `2.31`, Cal `2.23`) and underperformed Base in OOS 2025–2026 (`₹94.9k`/`₹98.2k` vs `₹102.6k`).
- **RBI MPC & Union Budget Event-Crush (`P2-D`):** Rejected. Pre-event 24h roll freeze fired `0` times in 5 years; post-event `55%` harvest triggered 3 extra rolls on V2.2.0 and lost on all 3 (`-₹5,469` total; `-₹3,342` on V2.1.0).
- **VIX Delta + Live VIX Sigma (`P2-I`):** Rejected (`-₹32,945` on V2.2.0, `-₹49,964` on V2.1.0; double-counts low IV).
- **Decision:** Freeze **V2.2.0** (`Fixed 0.20 CE`, `0.05 PE`, `75%` decay, Option A safe roll-down) cleanly.

### D. BANKNIFTY V2.2.0 Engine Hardening (Dec 24)
- Applied exact parity updates to both [strategies/liveonopenalgo/banknifty_covered_call.py](file:///Users/mac/Desktop/openalgo/strategies/liveonopenalgo/banknifty_covered_call.py) and [backtesting/banknifty_covered_call/banknifty_covered_call.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/banknifty_covered_call.py):
  - `emit_heartbeat()` now includes `pid` and `timestamp_epoch` for `watchdog.py` compatibility.
  - `is_market_hours()` extended from `15:30` → `15:45` IST Mon–Fri to match `nifty_covered_call.py` & `watchdog.py`.
  - CLI `--mode` now respects `TRADING_MODE` or `MODE` env vars with a safe default of **`ANALYZE`** (never auto-flips to `LIVE`).
  - Fixed unescaped `%` in `--max-extension` `argparse` help string (`%%`), which previously crashed CLI startup on Python 3.14 (`ValueError: badly formed help string`).
- **Current Pre-Open Signal (`2026-12-23` close):** **STAY FLAT** — `Close 62,973.4 > EMA40 61,967.5` (`+1.62%`, cooled from `+9.1%`), `ATR_band 62,211.8` PASS, `ADX 38.39` PASS, **`+DI 17.55 < -DI 22.34` FAIL**. `2026-12-29` is `6 DTE`; `2027-01-25` is **`32 DTE`** (watch for `+DI > -DI` cross in `PAPER` mode).

---

## 📌 1. Current Work & Objective Summary
- **Primary Objectives:**
  1. **SENSEX (V2.1.0):** Full production parity with BankNifty, VectorBT parameter optimization, Option A Safe Roll-Down validation, strict **1-lot lock**, and institutional Quant Council approval (**93.1 / 100**).
  2. **BANKNIFTY (V2.2.0):** Upgraded production & digital twin engines to **Regime-Confirmed Trend Filter & Defensive Collar** (Phase 1 of BANKNIFTY Quant Council), validated on `2,752,737` empirical option quotes across `1,210` sessions (2022–2026).
  3. **Multi-Index Quant Research:** Portfolio Greek Optimization Engine (PGOE), dynamic delta / empirical option chain reconciliation, and MIDCPNIFTY walk-forward research (`DEV 2022–2023 / VAL 2024 / OOS 2025–2026`).
- **Verification Status (Verified `2026-12-24`):**
  - `.venv/bin/pytest test/test_banknifty_covered_call.py test/test_banknifty_paper_execution_adapter.py -v`: **35/35 PASSED**
  - `.venv/bin/python backtesting/banknifty_covered_call/simulate_regime_confirmed_collar.py`: **COMPLETED & VERIFIED** (`2022-01-03` → `2026-12-23`, V2.2.0 `₹197,457.29` vs V2.1.0 `₹80,932.58`)
  - `.venv/bin/python backtesting/banknifty_covered_call/research_phase2_vix_and_events.py`: **COMPLETED & VERIFIED** (Phase 2 rejected; V2.2.0 frozen)
  - `.venv/bin/pytest test/test_sensex_covered_call.py -v`: **8/8 PASSED** *(last verified `2026-12-01`; run separately because both import `test_pre_deployment_validation`)*
  - `.venv/bin/python strategies/liveonopenalgo/sensex.py --test`: **ALL 7 SAFETY INVARIANTS PASSED** *(last verified `2026-12-01`)*

---

## 📂 2. Completed Milestones & Deliverables

### A. SENSEX Production Architecture (V2.1.0)
- **Files:**
  - [strategies/liveonopenalgo/sensex_covered_call.py](file:///Users/mac/Desktop/openalgo/strategies/liveonopenalgo/sensex_covered_call.py) (Production Engine, ~1,530 lines)
  - [strategies/liveonopenalgo/sensex.py](file:///Users/mac/Desktop/openalgo/strategies/liveonopenalgo/sensex.py) (CLI & Strategy Entrypoint)
  - [backtesting/sensex_covered_call/sensex_covered_call.py](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/sensex_covered_call.py) (Digital Twin)
  - [backtesting/sensex_covered_call/sensex.py](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/sensex.py) (Digital Twin CLI)
- **Key Specifications Implemented:**
  - **Exchange & Underlying:** `BFO` for derivatives, `BSE` (`SENSEX`) for index.
  - **Single Lot Mandate:** `DEFAULT_LOTS = 1` (strictly `10` shares per leg, locked and validated).
  - **Market Hours:** `09:15` to `15:45` IST (BSE F&O close).
  - **Baseline Volatility:** `0.15` (15%).
  - **Trend Filter:** 40-day EMA (`DEFAULT_EMA_SPAN = 40`).
  - **Income Leg:** Short ~0.30 Delta Call Option (`DEFAULT_CALL_TARGET_DELTA = 0.30`).
  - **Tail-Risk Floor:** Long ~0.07 Delta Put Option (`DEFAULT_PUT_TARGET_DELTA = 0.07`).
  - **Option A Safe Roll-Down Engine:** Pullback decay harvesting enabled strictly with the **Cost-Basis Strike Floor** ($K_{new} \ge F_{entry}$), completely eliminating the Capped Recovery Trap (0 breaches across 7 years).
  - **Rally Defense Roll:** 3.0x premium multiplier triggers roll up & out when $\text{DTE} \ge 15$.
  - **Risk Controls:** Hard net MTM loss cap of **-₹25,000** with atomic position liquidation.
  - **Broker Safeguards:** Fail-closed broker reconciliation (orderbook + positionbook), auto-adoption of pre-existing SENSEX covered calls/collars, atomic two-phase fill verification, and emergency orphaned futures unwinds.
  - **Monitoring:** Watchdog heartbeat (`sensex_covered_call_heartbeat.json`) and formatted HTML Telegram alerts with interactive navigation buttons.

### B. Research & Optimization Deliverables
- **VectorBT Parameter Optimization (140 Combinations Across 2019–2026):**
  - Script: [backtesting/sensex_covered_call/SENSEX_covered_call_optimize.py](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/SENSEX_covered_call_optimize.py)
  - CSV Results: [backtesting/sensex_covered_call/SENSEX_covered_call_optimization_results.csv](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/SENSEX_covered_call_optimization_results.csv)
  - Interactive Visualizer: [backtesting/sensex_covered_call/SENSEX_covered_call_heatmaps.html](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/SENSEX_covered_call_heatmaps.html) (Plotly 8-subplot dark theme)
- **Option A Safe Roll-Down Research:**
  - Backtest Script: [backtesting/sensex_covered_call/research/backtest_safe_roll_down.py](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/research/backtest_safe_roll_down.py)
  - Metrics CSV: [backtesting/sensex_covered_call/reports/safe_roll_down_backtest_metrics.csv](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/reports/safe_roll_down_backtest_metrics.csv)
  - Research Report: [backtesting/sensex_covered_call/reports/SAFE_ROLL_DOWN_RESEARCH_REPORT.md](file:///Users/mac/Desktop/openalgo/backtesting/sensex_covered_call/reports/SAFE_ROLL_DOWN_RESEARCH_REPORT.md)
  - Key Finding: Proved Naive Roll-Down traps traders 80% of the time. Option A Safe Roll-Down delivered **₹2,47,498 Net PnL**, **63.64% Win Rate**, and **0 breaches**.

### C. Quant Council Institutional Deliberation
- **Status:** Unanimously Approved (**Score: 93.1 / 100**).
- **Mandate:** Confirmed strictly for **1 Lot (10 shares)** deployment with the 3-Leg Defensive Collar architecture as the permanent baseline.

### D. BANKNIFTY Production Architecture (V2.2.0 — Regime-Confirmed Defensive Collar)
- **Files (exact 1,346-line parity):**
  - [strategies/liveonopenalgo/banknifty_covered_call.py](file:///Users/mac/Desktop/openalgo/strategies/liveonopenalgo/banknifty_covered_call.py) (Production Engine)
  - [backtesting/banknifty_covered_call/banknifty_covered_call.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/banknifty_covered_call.py) (Digital Twin)
  - [backtesting/banknifty_covered_call/banknifty_covered_call_validated.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/banknifty_covered_call_validated.py) (Export Wrapper)
  - [strategies/paper_trading/banknifty_paper_execution_adapter.py](file:///Users/mac/Desktop/openalgo/strategies/paper_trading/banknifty_paper_execution_adapter.py) (Paper Execution Adapter)
  - [test/test_banknifty_covered_call.py](file:///Users/mac/Desktop/openalgo/test/test_banknifty_covered_call.py) & [backtesting/banknifty_covered_call/test_rolling_defensive_collar.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/test_rolling_defensive_collar.py)
- **Key Specifications Implemented:**
  - **Exchange & Lot Size:** `NFO`, `DEFAULT_LOT_SIZE = 30` (1 lot default).
  - **Regime-Confirmed 40-EMA Trend Filter (`15 <= DTE <= 35`):**
    - `+DI(14) > -DI(14)`
    - `ADX(14) >= 17.5` (or `>= 15.0` with positive 3-day slope)
    - `Spot >= 40-EMA + 0.25 * ATR(14)` (noise buffer)
    - `Spot <= 40-EMA * 1.035` (parabolic overextension cap)
  - **3-Leg Defensive Collar & Rolling:** Long 1 lot Futures + Short `0.20` Delta CE + Long `0.05` Delta PE; `75%` decay harvest (`DEFAULT_HARVEST_DECAY_PCT = 0.75`) with Option A Safe Roll-Down ($K_{\text{new}} \ge F_{\text{entry}}$); `3.0x` rally defense roll (`DTE >= 15`); `DTE <= 10` expiry roll; `-₹30,000` hard net MTM loss cap.
- **Empirical Simulation Results (`2022–2026`, `1,210` sessions, `2,752,737` option quotes):**
  - Script: [backtesting/banknifty_covered_call/simulate_regime_confirmed_collar.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/simulate_regime_confirmed_collar.py)
  - **Net Realized P&L:** **₹197,457.29** (`49.36%` RoC on ₹4L) vs `₹107,189.34` (`26.80%` RoC) in V2.1.0 (**+₹90,267.95 / +84.2%**).
  - **Win Rate & Profit Factor:** **58.06%** (`18W/13L`, 31 campaigns) & **2.07 PF** vs `53.06%` (`26W/23L`, 49 campaigns) & `1.25 PF` in V2.1.0.
  - **Drawdown & Efficiency:** Max MTM Drawdown cut from `₹218,496.68 (35.12%)` to **₹102,199.73 (18.71%)**; Worst Campaign MAE `-₹41,122.46` vs `-₹65,649.32`; Calmar **1.93** vs `0.49`; 2024 sideways churn loss cut by **+₹62,739.91** (`-₹96,459.29` → `-₹33,719.38`).
- **BANKNIFTY Quant Council Deliberation (4-Agent Session, `2026-12-01 00:42–00:59 IST`):**
  - **`regime_trend_quant` (Systematic Trend & Alpha):** Proposed `ADX(14) >= 17.5` + `ATR(14)` noise band (`+0.25 * ATR`) + `+DI > -DI` + `+3.5%` parabolic overextension cap to eliminate 2024 sideways chop. **UNANIMOUSLY APPROVED (Phase 1 — Implemented & Verified in V2.2.0).**
  - **`vol_greek_quant` (Options Market Maker):** Proposed Dynamic VIX/IV Rank Call Delta ($\Delta \in [0.15, 0.25]$: `0.25` in low IV `VIX < 13`, `0.15` in high IV `VIX > 20`) + RBI MPC / Budget volatility crush rules (freeze rolling 24h pre-event; compress decay harvest `75% -> 55%` post-event). **APPROVED WITH RISK BOUNDS (Deferred to Phase 2 — Not yet implemented).**
  - **`risk_adversary` (Chief Risk Officer / CRO):** Mandated $0.15 \le \Delta_{\text{Call}} \le 0.30$, $\Delta_{\text{Put}} \ge 0.05$, walk-forward OOS guardrails, and inviolable 3-leg floor. **RATIFIED.**
  - **`spread_architect` (Derivatives Structurer):** Proposed Funded Bear Put Spread Floor (`0.05 PE / 0.015 PE`) & alpha-funded momentum booster. **VETOED BY CRO** (leaves tail risk open below `-11%` and suffers `30%–50%` bid-ask liquidity cliff in `<0.05Δ` monthly NFO strikes).
  - **Structuring Memo Artifact:** [BANKNIFTY_COLLAR_STRUCTURING_MEMO_V2.2.0.md](file:///Users/mac/.gemini/antigravity-cli/brain/a17d264b-f90b-4824-8d60-17a2f3656ff2/BANKNIFTY_COLLAR_STRUCTURING_MEMO_V2.2.0.md) | **Council Session:** [50eb03cf-5bb4-4184-8d05-a226388f1271](conversation://50eb03cf-5bb4-4184-8d05-a226388f1271)

### E. Active Quant Research Tracks (Nov 30 – Dec 1)
1. **BANKNIFTY Portfolio Greek Optimization Engine (PGOE):**
   - Orchestrator: [backtesting/banknifty_covered_call/greek_optimization/main_pgoe_runner.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/greek_optimization/main_pgoe_runner.py)
   - Modules: `greek_calculator.py` (Black-76 vs Black-Scholes, analytical vs finite-difference Greeks), `option_volatility_surface.py`, `greek_backtest_engine.py`, `greek_scenario_engine.py` (20 stress scenarios), `greek_attribution.py`, `portfolio_greeks.py`, `portfolio_optimizer.py` (DEV `2022–2023`, VAL `2024`, OOS `2025–2026`).
2. **BANKNIFTY Empirical Option Chain, VectorBT & Dynamic Delta Research:**
   - Scripts: [BANKNIFTY_covered_call_optimize.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/BANKNIFTY_covered_call_optimize.py), [dynamic_delta_regime_researcher.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/dynamic_delta_regime_researcher.py), [final_independent_reconciler.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/final_independent_reconciler.py), [empirical_settlement_validator.py](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/empirical_settlement_validator.py).
   - Heatmap Artifact: [BANKNIFTY_covered_call_heatmaps.html](file:///Users/mac/Desktop/openalgo/backtesting/banknifty_covered_call/BANKNIFTY_covered_call_heatmaps.html).
3. **MIDCPNIFTY Covered Call / Collar Research:**
   - Scripts: [midcpnifty_runner.py](file:///Users/mac/Desktop/openalgo/backtesting/midcpnifty_covered_call/midcpnifty_runner.py), [midcpnifty_backtest_engine.py](file:///Users/mac/Desktop/openalgo/backtesting/midcpnifty_covered_call/midcpnifty_backtest_engine.py), [midcpnifty_pricer.py](file:///Users/mac/Desktop/openalgo/backtesting/midcpnifty_covered_call/midcpnifty_pricer.py), [midcpnifty_specs.py](file:///Users/mac/Desktop/openalgo/backtesting/midcpnifty_covered_call/midcpnifty_specs.py) (console-only walk-forward DEV/VAL/OOS with variable lot sizes & statutory friction).
4. **Strategy Governance & Log Oracle:**
   - Testing-only backtesting SOP: [backtesting/BACKTESTING_TESTING_ONLY_SOP.md](file:///Users/mac/Desktop/openalgo/backtesting/BACKTESTING_TESTING_ONLY_SOP.md)
   - Strategy Oracle diagnostics: [services/strategy_oracle.py](file:///Users/mac/Desktop/openalgo/services/strategy_oracle.py) & [STRATEGY_ORACLE_REPORT.md](file:///Users/mac/Desktop/openalgo/STRATEGY_ORACLE_REPORT.md).

---

## 🚀 3. Resume Instructions (After Computer Reboot)

When you turn on the computer and open the terminal, run the following commands from `/Users/mac/Desktop/openalgo`:

1. **Verify Environment & Tests (SENSEX + BANKNIFTY):**
   ```bash
   cd /Users/mac/Desktop/openalgo
   .venv/bin/python strategies/liveonopenalgo/sensex.py --test
   .venv/bin/pytest test/test_sensex_covered_call.py
   .venv/bin/pytest test/test_banknifty_covered_call.py test/test_banknifty_paper_execution_adapter.py -v
   ```
2. **Run BANKNIFTY V2.2.0 Strategy or Empirical Backtest:**
   ```bash
   .venv/bin/python strategies/liveonopenalgo/banknifty_covered_call.py --mode ANALYZE
   .venv/bin/python strategies/liveonopenalgo/banknifty_covered_call.py --mode PAPER
   .venv/bin/python backtesting/banknifty_covered_call/simulate_regime_confirmed_collar.py
   ```
3. **Run Quant Research Runners (Console-Only):**
   ```bash
   .venv/bin/python backtesting/banknifty_covered_call/greek_optimization/main_pgoe_runner.py
   .venv/bin/python backtesting/midcpnifty_covered_call/midcpnifty_runner.py
   ```
4. **Run SENSEX Strategy (Analyze / Paper) & Inspect State:**
   ```bash
   .venv/bin/python strategies/liveonopenalgo/sensex.py --mode ANALYZE
   .venv/bin/python strategies/liveonopenalgo/sensex.py --mode PAPER
   cat strategies/liveonopenalgo/sensex_covered_call_state.json
   cat strategies/liveonopenalgo/sensex_covered_call_heartbeat.json
   ```

---

## 💡 4. Checkpoint Protocol
- All code, backtests, reports, test suites, and state files are saved to disk.
- **Note:** `banknifty_covered_call/` files, `strategies/liveonopenalgo/banknifty_covered_call.py`, `strategies/paper_trading/banknifty_paper_execution_adapter.py`, and `backtesting/banknifty_covered_call/research_phase2_vix_and_events.py` are currently untracked (`??`) in git — commit when ready.
- **Next Recommended Action:** Start BANKNIFTY V2.2.0 in 1-lot `PAPER` mode to watch the Dec→Jan (`2027-01-25`) rollover and collect real fill/slippage/heartbeat telemetry (do not run live alongside `NIFTY_COVERED_CALL` until correlated drawdown is reviewed).
