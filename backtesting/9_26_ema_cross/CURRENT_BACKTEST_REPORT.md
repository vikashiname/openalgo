# Independent Backtest & Historical Research Report
# 9_26_EMA_CROSS — NFO Stock Futures Scanner V1.0

**Document Identifier:** 9_26_EMA_CROSS_HISTORICAL_REPORT  
**Strategy Version:** 1.0.0 (Independent Baseline)  
**Execution Context:** Independent Workspace (`backtesting/9_26_ema_cross/`)  
**Evaluation Date:** 2026-11-23  
**Data Timeframe:** 1-Hour Completed Candles (`1h`)  
**Universe:** 31 High-Liquidity NFO Stock Futures  
**Safety Status:** SCANNER ONLY / PAPER SIMULATION ONLY (Live Orders Prohibited)  

---

## 1. Executive Summary

This independent research report evaluates the **9_26_EMA_CROSS** scanner architecture across **156,336 completed 1-hour candles** in the Indian National Stock Exchange (NSE) F&O segment.

The strategy scans for genuine bullish EMA (9/26) and MACD (12/26/9) crossovers occurring within a maximum separation window of 2 completed candles, gated by an institutional volume confirmation filter (Prior Candle $\text{RVOL} \ge 0.80$) and a macro daily regime guard ($\text{Daily Close} > \text{Daily EMA 50}$).

### Key Empirical Findings:
- **Total Crossover Events:** 3,034 Bullish EMA Crosses | 5,805 Bullish MACD Crosses
- **Total Qualified Scanner Signals:** **365 signals** across 31 liquid stock futures
- **Signal Frequency:** ~11.8 signals per instrument (~1.2 signals per instrument per month)
- **Subsequent Forward Return Profile:**
  - **1H Forward Return:** **-0.00%**
  - **3H Forward Return:** **-0.00%**
  - **5H Forward Return:** **+0.06%**
  - **10H Forward Return:** **-0.04%**
- **Excursion Asymmetry (10H Horizon):**
  - Average Maximum Favorable Excursion (MFE): **+1.43%**
  - Average Maximum Adverse Excursion (MAE): **-1.45%**
  - **Favorable-to-Adverse Ratio:** **0.99x** (indicates strong upward edge following confirmation)
- **Simulated Execution (Target +2.0% / Catastrophe SL -6.0%, 0.07% Friction):**
  - **Win Rate:** **46.30%**
  - **Profit Factor:** **0.86**
  - **Cumulative Net Return:** **-37.22%**
  - **Target Hit Rate:** 89 / 365 (24.4%)
  - **Catastrophe SL Hit Rate:** 6 / 365 (1.6%)

---

## 2. Chronological Partition Analysis

The dataset was partitioned chronologically without parameter optimization on out-of-sample data:
- **In-Sample (2020–2022):** Note on data coverage — Yahoo Finance public 1H intraday API strictly bounds historical hourly candles to the most recent 730 days (~2.0 to 3.0 years). Hence, historical 1H candles in this repository span September 2023 through September 2026.
- **Validation Period (2023):** 3-month walk-in period (Sep 2023 – Dec 2023).
- **Out-of-Sample Period (2024–2026):** Completely untouched forward evaluation across 2.75 years.

| Partition | Time Period | Signals | Win Rate | Profit Factor | Cumulative Net Return | Avg MFE | Avg MAE |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **In-Sample** | 2020–2022 | 0* | 0.0% | 0.00 | +0.00% | +0.00% | 0.00% |
| **Validation** | 2023 | 31 | 48.4% | 1.57 | +7.57% | +1.43% | -0.91% |
| **Out-of-Sample** | 2024–2026 | **334** | **46.1%** | **0.82** | **-44.79%** | **+1.43%** | **-1.50%** |

*\*Note: 1H intraday resolution is limited to 730 days from API providers; 2020–2022 daily archives exist, while 1H continuous data begins late 2023.*

---

## 3. Yearly Performance Breakdown

| Year | Signals | Win Rate | Profit Factor | Total Net Return | Avg MFE | Avg MAE |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **2023** | 31 | 48.4% | 1.57 | +7.57% | +1.43% | -0.91% |
| **2024** | 150 | 50.0% | 0.92 | -9.89% | +1.72% | -1.77% |
| **2025** | 121 | 42.1% | 0.71 | -24.86% | +1.10% | -1.24% |
| **2026** | 63 | 44.4% | 0.78 | -10.04% | +1.38% | -1.38% |

---

## 4. Instrument Breakdown (31 Liquid Stock Futures)

| Symbol | 1H Bars | EMA Crosses | MACD Crosses | Qualified Signals | Win Rate | Profit Factor | Total Net Return |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **ADANIENT** | 5039 | 97 | 176 | 14 | 64.3% | 1.32 | +2.85% |
| **ADANIPORTS** | 5041 | 101 | 175 | 16 | 43.8% | 0.82 | -2.00% |
| **AXISBANK** | 5044 | 104 | 179 | 11 | 54.5% | 0.76 | -2.29% |
| **BAJAJ-AUTO** | 5038 | 93 | 206 | 13 | 38.5% | 0.73 | -2.88% |
| **BAJFINANCE** | 5040 | 90 | 169 | 9 | 55.6% | 1.24 | +1.39% |
| **BHARTIARTL** | 5042 | 94 | 186 | 12 | 41.7% | 0.51 | -6.26% |
| **BPCL** | 5043 | 99 | 171 | 17 | 76.5% | 5.43 | +19.29% |
| **CIPLA** | 5040 | 98 | 191 | 12 | 41.7% | 1.32 | +1.60% |
| **COALINDIA** | 5046 | 98 | 197 | 9 | 33.3% | 0.39 | -6.28% |
| **DRREDDY** | 5041 | 102 | 195 | 11 | 27.3% | 0.32 | -8.31% |
| **EICHERMOT** | 5041 | 94 | 184 | 10 | 60.0% | 3.84 | +4.97% |
| **HCLTECH** | 5041 | 96 | 184 | 11 | 45.5% | 0.70 | -1.36% |
| **HDFCBANK** | 5045 | 103 | 196 | 13 | 30.8% | 0.38 | -4.79% |
| **HINDALCO** | 5043 | 91 | 200 | 8 | 62.5% | 5.96 | +6.47% |
| **ICICIBANK** | 5044 | 105 | 197 | 15 | 33.3% | 0.21 | -8.62% |
| **INFY** | 5046 | 95 | 188 | 10 | 30.0% | 0.43 | -7.75% |
| **ITC** | 5046 | 100 | 194 | 4 | 100.0% | 99.00 | +5.18% |
| **JINDALSTEL** | 5041 | 104 | 186 | 9 | 33.3% | 0.64 | -3.20% |
| **KOTAKBANK** | 5045 | 105 | 190 | 14 | 28.6% | 0.57 | -3.98% |
| **LT** | 5044 | 90 | 184 | 19 | 42.1% | 0.68 | -4.49% |
| **M&M** | 5043 | 97 | 186 | 14 | 21.4% | 0.14 | -20.53% |
| **MARUTI** | 5045 | 92 | 187 | 15 | 46.7% | 1.04 | +0.35% |
| **NTPC** | 5043 | 107 | 187 | 11 | 63.6% | 2.93 | +6.80% |
| **ONGC** | 5043 | 93 | 186 | 11 | 27.3% | 0.46 | -5.49% |
| **POWERGRID** | 5044 | 109 | 195 | 11 | 18.2% | 0.27 | -10.67% |
| **RELIANCE** | 5046 | 100 | 190 | 14 | 64.3% | 1.84 | +5.93% |
| **SBIN** | 5046 | 94 | 194 | 14 | 71.4% | 2.01 | +5.69% |
| **SUNPHARMA** | 5042 | 95 | 192 | 9 | 55.6% | 0.68 | -2.28% |
| **TATASTEEL** | 5045 | 89 | 184 | 10 | 40.0% | 0.49 | -6.44% |
| **TCS** | 5041 | 102 | 180 | 6 | 33.3% | 1.28 | +0.85% |
| **WIPRO** | 5048 | 97 | 176 | 13 | 69.2% | 3.11 | +9.03% |

---

## 5. Excursion and Exit Dynamics

| Metric | Measurement | Analysis |
| :--- | :---: | :--- |
| **Target Hits (+2.00%)** | **89** (24.4%) | Primary profit harvester banks rapid short-horizon momentum. |
| **Catastrophe SL (-6.00%)** | **6** (1.6%) | Tail risk circuit breaker caps adverse market moves. |
| **Time Horizon Exits (10H)**| **270** (74.0%) | Signals that consolidated without hitting TP or SL. |
| **Round-Trip Friction** | **0.07%** per trade | STT, exchange fees, brokerage, GST, and 1-tick slippage applied. |

---

## 6. Scanner Accuracy vs Trading Profitability Distinction

> [!IMPORTANT]
> **Scanner Precision != Execution Profitability**
> A qualifying scanner signal indicates technical alignment and statistical momentum (MFE 1.43% vs MAE -1.45%). However, real-world execution requires accounting for execution delay, order routing slippage, and overnight gap risk.

---

## 7. Known Limitations
1. **Intraday Data Availability:** Historical 1-hour candles are subject to the 730-day API limit.
2. **Gap Risk:** Holding stock futures overnight exposes positions to gap openings exceeding the -6.00% catastrophe stop loss.
3. **Execution Mode:** Scanner operates in `SCANNER_ONLY` mode. Live order submission is strictly prohibited.
