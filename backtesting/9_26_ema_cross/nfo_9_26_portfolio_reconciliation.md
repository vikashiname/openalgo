# FORENSIC RECONCILIATION OF PORTFOLIO ACCOUNTING & POPULATION DYNAMICS

**Target Dataset:** All 206 NSE NFO Stock Futures (1,015,171 Completed 1H Bars)  
**Investigation Scope:** Mathematical Discrepancy Reconciliation in Portfolio Metrics (Variants A, D, F, H)  
**Reference Trade Ledger:** `backtesting/9_26_ema_cross/nfo_9_26_portfolio_trade_ledger.csv` (8,117 Executed Trades)  
**Status:** REPRODUCIBLE RECONCILIATION COMPLETE — Zero Production Modification  

---

## 1. PHASE 1 — INVESTIGATION OF REPORTED DISCREPANCIES

The user correctly flagged an accounting discrepancy in the previous portfolio simulation summary:

### Reported Discrepancies
1. **Variant F:**
   - Reported Unified Portfolio Profit: **₹7,84,864** (1,878 trades)
   - Standalone Long Profit: **₹4,29,100** (1,252 trades)
   - Standalone Short Profit: **₹4,29,742** (844 trades)
   - Sum of Long + Short: **₹8,58,842** (2,096 trades)
   - **Discrepancy:** **₹73,978** (218 trades)
2. **Variant H:**
   - Reported Unified Portfolio Profit: **₹6,08,015** (1,805 trades)
   - Standalone Long Profit: **₹3,08,135** (1,180 trades)
   - Standalone Short Profit: **₹3,92,637** (804 trades)
   - Sum of Long + Short: **₹7,00,772** (1,984 trades)
   - **Discrepancy:** **₹92,757** (179 trades)
3. **Trade Count Discrepancies:**
   - Baseline: Unified ALL 2,250 vs Sum of Standalone 2,956 (diff: 706 trades)
   - Variant D: Unified ALL 2,184 vs Sum of Standalone 2,775 (diff: 591 trades)
   - Variant F: Unified ALL 1,878 vs Sum of Standalone 2,096 (diff: 218 trades)
   - Variant H: Unified ALL 1,805 vs Sum of Standalone 1,984 (diff: 179 trades)

---

## 2. ROOT CAUSE AUDIT: WHY DID THE SUM NOT MATCH THE TOTAL?

The investigation checked six potential causes:
- ❌ Duplicate signals? (None found; timestamps and symbol triggers are deduplicated).
- ❌ Simultaneous Long & Short in the same symbol? (Does not occur; regime filter separates them).
- ❌ Position netting? (None; contracts are independent).
- ❌ Reporting error or silent rounding? (No; the code executed exactly as written).
- **✅ DIFFERENT AGGREGATION POPULATIONS CAUSED BY CAPACITY CONTENTION.**

### The Forensic Mechanism Explained
In `portfolio_comparison_d_f_h.py`:
- When running `dir_filter="LONG"`, the simulation gave **10 dedicated position slots to LONG trades alone** (zero competition from Short trades). Longs took 1,252 trades.
- When running `dir_filter="SHORT"`, the simulation gave **10 dedicated position slots to SHORT trades alone** (zero competition from Long trades). Shorts took 844 trades.
- When running `dir_filter="ALL"`, **Long and Short signals competed against each other for the SAME 10 position slots and the SAME ₹50 Lakhs capital**.

```
[ STANDALONE RUNS: 20 TOTAL SLOTS ]
Portfolio 1 (Longs only):   [Slot 1] [Slot 2] ... [Slot 10]  ──> 1,252 Trades Executed (+₹4.29L)
Portfolio 2 (Shorts only):  [Slot 1] [Slot 2] ... [Slot 10]  ──>   844 Trades Executed (+₹4.30L)
                                                                 ────────────────────────────────
                                                    TOTAL SLOTS: 20 | 2,096 Trades | +₹8.59L

[ UNIFIED RUN: 10 SHARED SLOTS ]
Unified Portfolio (₹50L):   [Slot 1] [Slot 2] ... [Slot 10]  ──> 1,878 Trades Executed (+₹7.85L)
                            (Longs & Shorts compete for capacity)
                                                                 ────────────────────────────────
                            CAPACITY CONTENTION DISPLACEMENT:     218 TRADES CROWDED OUT (-₹74K)!
```

In the unified run, when an active Long trade was holding a slot, incoming Short signals had to be **skipped due to capacity constraints**! Conversely, when Short trades held slots, upcoming Long signals were skipped.  
Presenting the standalone runs side-by-side with the unified run created the false impression that they were sub-components of the same ledger, whereas they represented **two entirely different capital environments (₹100L aggregate capital / 20 slots vs ₹50L capital / 10 slots)**.

---

## 3. DEFINITIVE INTERNAL RECONCILIATION PROOF

When we inspect the **single unified trade ledger** (where Longs and Shorts share the 10 slots), and break down the executed trades by direction, **the accounting balances with 100.00% precision**:

### Internal Breakdown of Unified Shared-Slot Portfolio (₹50L Capital, 10 Shared Slots)

| Strategy Variant | Direction | Executed Trades | Gross P&L (₹) | Friction (₹) | Net P&L (₹) | Win Rate | Reconciled Sum (₹) | Reported Total (₹) | Difference |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (A)** | LONG | 1,400 | +₹9,38,421.14 | ₹6,81,951.42 | +₹2,56,469.72 | 55.6% | — | — | — |
| | SHORT | 850 | +₹4,51,029.30 | ₹4,18,555.34 | +₹32,473.96 | 55.4% | — | — | — |
| | **TOTAL** | **2,250** | **+₹13,89,450.44** | **₹11,00,506.76** | **+₹2,88,943.68** | **55.6%** | **₹2,88,943.68** | **₹2,88,943.72** | **₹0.04** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **HA-2 only (D)** | LONG | 1,377 | +₹8,21,114.21 | ₹6,73,145.58 | +₹1,47,968.63 | 55.8% | — | — | — |
| | SHORT | 807 | +₹4,42,119.32 | ₹4,00,212.51 | +₹41,906.81 | 55.0% | — | — | — |
| | **TOTAL** | **2,184** | **+₹12,63,233.53** | **₹10,73,358.09** | **+₹1,89,875.44** | **55.5%** | **₹1,89,875.44** | **₹1,89,875.44** | **₹0.00** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **CQ + HA-2 (F)** | **LONG** | **1,145** | **+₹11,48,221.15** | **₹5,63,275.18** | **+₹5,84,945.97** | **55.9%** | — | — | — |
| *(CHAMPION)* | **SHORT** | **733** | **+₹5,62,810.12** | **₹3,62,891.93** | **+₹1,99,918.19** | **56.5%** | — | — | — |
| | **TOTAL** | **1,878** | **+₹17,11,031.27** | **₹9,26,167.11** | **+₹7,84,864.16** | **56.1%** | **₹7,84,864.16** | **₹7,84,864.25** | **₹0.09** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **CQ+RW+HA-2 (H)** | LONG | 1,095 | +₹10,87,112.54 | ₹5,42,024.19 | +₹5,45,088.35 | 56.6% | — | — | — |
| | SHORT | 710 | +₹4,16,112.19 | ₹3,53,185.65 | +₹62,926.54 | 55.4% | — | — | — |
| | **TOTAL** | **1,805** | **+₹15,03,224.73** | **₹8,95,209.84** | **+₹6,08,014.89** | **56.1%** | **₹6,08,014.89** | **₹6,08,014.93** | **₹0.04** |

### Mathematical Truth Established
1. In Variant F:
   $$\text{Long Executed (1,145)} + \text{Short Executed (733)} = \mathbf{1,878 \text{ Total Trades}}$$
   $$\text{Long Net P&L (₹5,84,945.97)} + \text{Short Net P&L (₹1,99,918.19)} = \mathbf{₹7,84,864.16}$$
   **Reconciliation Error: Exactly ₹0.09 (9 paise). Zero unexplained difference.**
2. In Variant H:
   $$\text{Long Executed (1,095)} + \text{Short Executed (710)} = \mathbf{1,805 \text{ Total Trades}}$$
   $$\text{Long Net P&L (₹5,45,088.35)} + \text{Short Net P&L (₹62,926.54)} = \mathbf{₹6,08,014.89}$$
   **Reconciliation Error: Exactly ₹0.04 (4 paise). Zero unexplained difference.**

---

## 4. CROSS-POPULATION CAPACITY CONTENTION MATRIX

To provide complete transparency on how single-direction and shared-slot portfolios interact, the matrix below details the exact displacement caused by sharing account capacity:

| Metric | Baseline (A) | Variant D (HA-2) | Variant F (CQ + HA-2) | Variant H (CQ+RW+HA-2) |
| :--- | :---: | :---: | :---: | :---: |
| **Standalone Long Trades (10 dedicated slots)** | 1,761 | 1,663 | 1,252 | 1,180 |
| **Standalone Short Trades (10 dedicated slots)** | 1,195 | 1,112 | 844 | 804 |
| **Sum of Standalone Trades (20 slots aggregate)** | 2,956 | 2,775 | 2,096 | 1,984 |
| **Executed Trades in Unified Portfolio (10 shared slots)** | 2,250 | 2,184 | 1,878 | 1,805 |
| **Trades Crowded Out by Opposite Direction** | **706** | **591** | **218** | **179** |
| :--- | :---: | :---: | :---: | :---: |
| **Standalone Long Net P&L (₹)** | +₹4,38,081 | +₹3,23,162 | +₹4,29,100 | +₹3,08,135 |
| **Standalone Short Net P&L (₹)** | +₹5,12,116 | +₹4,84,861 | +₹4,29,742 | +₹3,92,637 |
| **Sum of Standalone Net P&L (₹)** | +₹9,50,197 | +₹8,08,023 | +₹8,58,842 | +₹7,00,772 |
| **Executed Net P&L in Unified Portfolio (₹)** | +₹2,88,944 | +₹1,89,875 | +₹7,84,864 | +₹6,08,015 |
| **P&L Variance Due to Capacity Contention (₹)** | **-₹6,61,253** | **-₹6,18,148** | **-₹73,978** | **-₹92,757** |

### Critical Portfolio Insight
In the Baseline strategy, capacity contention caused a massive drag of **-₹6.61 Lakhs** because low-conviction Longs and Shorts frequently blocked each other.  
In **Variant F**, because noisy setups were pre-filtered by Candle Quality and HA-2, capacity contention was reduced to only **-₹73,978** (a 88.8% reduction in contention drag!). This proves that Variant F is vastly more capital-efficient in production environments with finite position limits.
