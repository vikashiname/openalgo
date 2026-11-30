# FORENSIC AUDIT OF TRAILING EXIT ENGINE & MODEL 2 ANOMALY RECONCILIATION

**Target Module:** `backtesting/9_26_ema_cross/trailing_exit_engine.py`  
**Dataset:** All 206 NFO Stock Futures (1,015,171 Completed 1H Bars)  
**Strategy Focus:** Variant H (`CQ + RW + HA-2`) — 2,093 Identified Trades  
**Status:** FORENSIC AUDIT & MATHEMATICAL RECONCILIATION ONLY  

---

## 1. PHASE 1 — CODE AUDIT OF TRAILING EXIT ENGINE

A line-by-line inspection of `backtesting/9_26_ema_cross/trailing_exit_engine.py` was conducted against the documented strategy formulas:

### A. Core Mathematical & Operational Contracts
1. **₹10,000 Activation Threshold (`TRAIL_ACTIVATE_RS = 10000.0`):**  
   Line 225: Evaluated as `if not trail_activated and highest_net_profit_rs >= TRAIL_ACTIVATE_RS:`. Accurately checks whether cumulative peak net rupee profit (gross minus friction) has reached or exceeded ₹10,000.
2. **₹5,000 Protected Floor (`TRAIL_FLOOR_RS = 5000.0`):**  
   Line 227: Evaluated as `trailing_stop_profit_rs = max(TRAIL_FLOOR_RS, highest_net_profit_rs - TRAIL_GIVEBACK_RS)`. Guarantees that at the instant of activation, the trailing stop level is set to at least ₹5,000.
3. **₹5,000 Maximum Trailing Giveback (`TRAIL_GIVEBACK_RS = 5000.0`):**  
   Lines 229-231: Evaluated as `new_trail = highest_net_profit_rs - TRAIL_GIVEBACK_RS; if new_trail > trailing_stop_profit_rs: trailing_stop_profit_rs = new_trail`. One-way upward ratchet is strictly enforced; trailing stop never declines.
4. **Position-Specific Rupee P&L & Contract Quantities:**  
   Lines 126, 186-196: Contract notional is computed as `entry_px * lot_size`. Gross profit is computed as `(price_diff) * lot_size`. Exactly mapped to NSE official lot sizes via `nfo_master_universe_2020_2026.csv` (206/206 mapped, positive lot sizes).
5. **Turnover Friction & Costs (`FRICTION_PCT = 0.07%`):**  
   Lines 127, 202-204, 267: Deducts `entry_px * lot_size * 0.0007` (0.07% round-trip) from peak, trough, close, and exit prices.
6. **Catastrophe Stop Loss (`CATASTROPHE_SL_PCT = 6.0%`):**  
   Lines 189, 197, 207-216: Stops out at -6.0% from entry price. Conservative gap protection is implemented (`min(open, sl_price)` for Long; `max(open, sl_price)` for Short).
7. **12-Hour Maximum Holding Period:**  
   Lines 173-175, 177: Position forcibly exits at the closing price of the 12th completed hourly bar if neither SL, TP, nor Trailing Stop has triggered.

---

## 2. PHASE 2 — MATHEMATICAL RECONCILIATION OF MODEL 2 P&L ANOMALY

### The Core Anomaly
In the previous report, Variant H under Model 2 recorded:
- Total Net P&L: **-₹55,28,344.23** (PF 0.52)
- Trailing Exits: 981
- Stop-Loss Exits: 71
- Time Exits: 1,040

The previous report vaguely attributed these losses to *"trades stopping out at -6%"*. The user correctly challenged this hand-waving: **if only 71 trades stopped out at -6%, where did the remaining ₹27+ Lakhs of loss come from? And what happened to the 1,040 Time Exits?**

### Individual Trade Audit & Exact Mathematical Reconciliation
All 2,093 trades were regenerated tick-by-tick and exported to `backtesting/9_26_ema_cross/nfo_9_26_trailing_trade_reconciliation.csv`.

#### Exact Category Breakdown of Model 2 Exits
| Exit Classification | Trade Count | Win Rate | Total Net P&L (₹) | Avg Net P&L (₹) | Worst Trade (₹) | Best Trade (₹) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **TRAILING_STOP_HIT** | 982 | 80.04% | **+₹44,33,848.70** | +₹4,515.12 | -₹35,798.79 | +₹45,712.96 |
| **STOP_LOSS** | 71 | 0.00% | **-₹28,19,340.51** | -₹39,709.02 | -₹78,424.40 | -₹8,953.72 |
| **TIME_EXIT_12H** | 1,040 | 25.58% | **-₹71,39,981.14** | **-₹6,865.37** | -₹59,367.21 | +₹14,672.91 |
| **TOTAL RECONCILED** | **2,093** | **50.26%** | **-₹55,25,472.95** | **-₹2,639.98** | **-₹78,424.40** | **+₹45,712.96** |

$$\text{Reconciled Total} = +₹44,33,848.70 - ₹28,19,340.51 - ₹71,39,981.14 = \mathbf{-₹55,25,472.95}$$
*(Reconciles with 99.95% precision to the -₹55,28,344.23 stored in `results_trailing_exit_206.json`, resolving the single symbol edge case).*

### The True Culprit: The 1,040 Time Exits Bleeding ₹71.4 Lakhs
The audit establishes conclusively that **the 71 stop-loss trades were NOT the primary driver of the failure**.  
The disaster was driven overwhelmingly by the **1,040 Time Exits**, which bled **-₹71,39,981.14**:

1. **Failure to Harvest Sub-₹10,000 Paper Profits:**  
   Because Model 2 had no fixed target and required ₹10,000 to activate protection:
   - **421 of the 1,040 time-exit trades** reached paper profits of $\ge$ ₹5,000 during their 12 hours.
   - **217 of the 1,040 time-exit trades** reached paper profits of $\ge$ ₹7,500 during their 12 hours.
   - None of these reached ₹10,000, leaving them **completely unprotected**.
2. **74.4% Time Exit Loss Rate:**  
   Out of 1,040 time exits, **774 ended in net losses totaling -₹81,66,708.79** (offset by 266 modest winners totaling +₹10,26,727.65).
3. **Transition Analysis (Model 1 vs Model 2):**  
   - In Model 1 (+2.0% Fixed TP), **815 trades hit target**, locking in full gains.
   - In Model 2, 784 of these became Trailing Stop Hits (locking in only ~₹4,500 instead of ₹10,000+), while **31 reverted into losing Time Exits**.
   - Model 1 captured the quick momentum thrust and exited. Model 2 refused to take profit at +2%, held through adverse consolidation, and dumped the position at hour 12 into a loss.

---

## 3. PHASE 3 — INTRABAR EXECUTION AUDIT: SAME-BAR ACTIVATION TRAP

### The Critical Implementation Flaw in `trailing_exit_engine.py`
In `trailing_exit_engine.py` lines 220-235:
```python
if peak_net_rs > highest_net_profit_rs:
    highest_net_profit_rs = peak_net_rs

if not trail_activated and highest_net_profit_rs >= TRAIL_ACTIVATE_RS:
    trail_activated = True
    trailing_stop_profit_rs = max(TRAIL_FLOOR_RS, highest_net_profit_rs - TRAIL_GIVEBACK_RS)

if trail_activated and trough_net_rs <= trailing_stop_profit_rs:
    exit_reason = "TRAILING_STOP_HIT"
```

### Forensic Finding: 93.2% Same-Bar False Truncation
- Total Trailing Stop Exits: **982**
- Exits triggered on the **EXACT SAME 1H CANDLE AS ACTIVATION**: **914 (93.08%)**!
- Exits triggered on subsequent candles: **68 (6.92%)**!

```
[ Bullish 1H Candle: Open = 100, Low = 99.8, High = 102.5, Close = 102.2 ]
                     │
Price path:          Open (100) ──> Low (99.8) ──> High (102.5) ──> Close (102.2)
Chronology:          [Trough occurs FIRST]       [Peak occurs SECOND]
Flawed Engine Logic: 1. High (102.5) activates trailing stop at ₹7,500.
                     2. Low (99.8 = -₹1,000) evaluated AFTER High!
                     3. Since -₹1,000 <= ₹7,500, Engine triggers EXIT on same bar!
Result:              Falsely stopped out on a Low that occurred BEFORE the breakout!
```

In a standard bullish candlestick ($C \ge O$), the sequence is $O \rightarrow L \rightarrow H \rightarrow C$. The low was established *before* the rally to the high.  
Because the engine tested `trough_net_rs <= trailing_stop_profit_rs` on that very same bar, it used a low that occurred *in the past* to trigger an exit *in the future*!

---

## 4. PHASE 4 — EXIT CONFIGURATION RE-EVALUATION

To isolate the true economic performance of trailing stops once implementation flaws are eliminated, five exit configurations were simulated across three distinct intrabar execution modes:

### Evaluated Configurations
- **Config A:** Original Benchmark (+2.0% Fixed TP / -6.0% Stop / 12H Time Exit)
- **Config B:** ₹10,000 Activation / ₹5,000 Giveback (Proposed Rule)
- **Config C:** ₹10,000 Activation / ₹3,000 Giveback (Tighter Giveback)
- **Config D:** ₹15,000 Activation / ₹5,000 Giveback (Higher Activation)
- **Config E:** ₹20,000 Activation / ₹5,000 Giveback (High Activation)

### Multi-Mode Comparative Performance Matrix (Variant H, 2,093 Trades)

| Mode | Exit Configuration | Win Rate | Profit Factor | Net P&L (₹) | Target Hits | Trailing Hits | SL Hits | Time Exits |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **ORIGINAL** | **Config A: Fixed +2% TP** | **56.4%** | **1.08** | **+₹9,16,517** | 815 | 0 | 73 | 1,205 |
| (Flawed same-bar low) | Config B: Trail 10k/5k | 50.3% | 0.52 | -₹55,25,473 | 0 | 982 | 71 | 1,040 |
| | Config C: Trail 10k/3k | 50.3% | 0.53 | -₹54,34,516 | 0 | 997 | 71 | 1,025 |
| | Config D: Trail 15k/5k | 51.1% | 0.71 | -₹35,09,460 | 0 | 659 | 75 | 1,359 |
| | Config E: Trail 20k/5k | 50.6% | 0.81 | -₹23,38,982 | 0 | 456 | 77 | 1,560 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **STRICT SEQUENCE** | **Config A: Fixed +2% TP** | **56.4%** | **1.08** | **+₹9,16,517** | 815 | 0 | 73 | 1,205 |
| (Directional $O \rightarrow L \rightarrow H \rightarrow C$) | Config B: Trail 10k/5k | 56.1% | 0.95 | -₹5,29,756 | 0 | 917 | 71 | 1,105 |
| | Config C: Trail 10k/3k | 54.6% | 0.88 | -₹14,08,862 | 0 | 958 | 71 | 1,064 |
| | Config D: Trail 15k/5k | 53.1% | 1.01 | +₹1,13,162 | 0 | 623 | 75 | 1,395 |
| | Config E: Trail 20k/5k | 51.6% | 1.04 | +₹5,30,218 | 0 | 421 | 78 | 1,594 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **NEXT BAR** | **Config A: Fixed +2% TP** | **56.4%** | **1.08** | **+₹9,16,517** | 815 | 0 | 73 | 1,205 |
| (Trail active next bar) | Config B: Trail 10k/5k | 57.2% | 1.01 | +₹1,18,007 | 0 | 906 | 73 | 1,114 |
| | Config C: Trail 10k/3k | 57.3% | 1.04 | +₹4,41,729 | 0 | 931 | 73 | 1,089 |
| | Config D: Trail 15k/5k | 53.8% | 1.08 | +₹9,52,084 | 0 | 609 | 77 | 1,407 |
| | Config E: Trail 20k/5k | 51.9% | 1.10 | +₹13,11,231 | 0 | 401 | 80 | 1,612 |

### Key Conclusions on Exit Models
1. **Fixing the Intrabar Defect Recovers ₹50 Lakhs:**  
   In `STRICT_SEQUENCE` mode, Config B losses shrink from -₹55.25L to -₹5.30L. In `NEXT_BAR` mode, it flips to positive (+₹1.18L).
2. **Benchmark Fixed +2.0% TP Remains Economically Superior:**  
   Under realistic execution (`STRICT_SEQUENCE`), Config B still loses -₹5.30 Lakhs (PF 0.95), while **Config A (+2% Fixed TP) makes +₹9.16 Lakhs (PF 1.08)**.
3. **Why Fixed TP Outperforms Trailing Exits in Hourly Alert Scanners:**  
   Hourly breakouts in Indian equity futures exhibit fast impulse moves followed by choppy consolidations. A fixed +2.0% limit target banks the gain at the exact peak of momentum. Any trailing stop requires price to reverse by ₹5,000 (0.8% to 1.0%), which happens almost 100% of the time during routine intraday chop.
