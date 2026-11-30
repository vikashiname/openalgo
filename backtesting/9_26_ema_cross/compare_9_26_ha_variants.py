"""
================================================================================
9/26 EMA CROSS: 8-VARIANT HEIKIN-ASHI & CANDLE QUALITY HISTORICAL COMPARISON
================================================================================
Compares 8 distinct filter configurations:
  1. Baseline (Original EMA 9/26 + MACD + RVOL >= 0.80 + Daily EMA 50)
  2. Variant A: CQ (Baseline + Directional Candle Quality: CLV, Range >= 0.25 ATR)
  3. Variant B: HA-1 (Baseline + 1-Candle Heikin-Ashi Trend Confirmation)
  4. Variant C: HA-2 (Baseline + 2-Candle Heikin-Ashi Trend Confirmation)
  5. Variant D: CQ + HA-1 (Baseline + CQ + HA-1)
  6. Variant E: CQ + HA-2 (Baseline + CQ + HA-2)
  7. Variant F: CQ + RW + HA-1 (Baseline + CQ + Rejection Wick <= 50% + HA-1)
  8. Variant G: CQ + RW + HA-2 (Baseline + CQ + Rejection Wick <= 50% + HA-2)

Evaluates across 31 Liquid Stock Futures on 1H Completed Bars (2023-2026).
Reports Bullish and Bearish results separately with:
  - Total Signals
  - Directional Success Rate (%) (6H positive return)
  - Follow-Through Rate (%) (MFE >= 1.0% and 6H return > 0)
  - False Breakout Rate (%) (MAE <= -1.5% before MFE reaches +0.75%)
  - Average MFE (%) & Average MAE (%)
  - Forward Returns (1H, 3H, 6H, 12H)
  - Win Rate (%) & Profit Factor (Simulated swing: TP +2.0%, SL -6.0%, Friction 0.07%)
  - Net Simulated PnL (%)
================================================================================
"""

import sys
import json
from pathlib import Path
from typing import Dict, List, Tuple, Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backtesting/9_26_ema_cross"))
sys.path.insert(0, str(REPO_ROOT))

import importlib
scanner_mod = importlib.import_module("9_26_ema_cross")
DEFAULT_31_UNIVERSE = scanner_mod.DEFAULT_31_UNIVERSE
DataProvider = scanner_mod.DataProvider

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    calculate_indicators,
    compute_heikin_ashi,
    evaluate_candle_and_wick_filter,
    evaluate_heikin_ashi_filter,
)

FRICTION_PCT = 0.07       # 0.07% round-trip friction
SWING_TP_PCT = 2.00       # +2.00% target
CATASTROPHE_SL_PCT = 6.00 # -6.00% catastrophe stop loss
FORWARD_WINDOW = 12       # 12 hours forward evaluation


def run_8_variant_comparison() -> Dict[str, Any]:
    provider = DataProvider()
    symbols = DEFAULT_31_UNIVERSE

    print(f"Loading 3-year hourly data across {len(symbols)} liquid NFO stock futures...")

    variants = [
        "baseline",
        "variant_a_cq",
        "variant_b_ha1",
        "variant_c_ha2",
        "variant_d_cq_ha1",
        "variant_e_cq_ha2",
        "variant_f_cq_rw_ha1",
        "variant_g_cq_rw_ha2",
    ]

    results: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        v: {"LONG": [], "SHORT": []} for v in variants
    }

    total_bars = 0

    for sym in symbols:
        raw_df = provider.get_hourly_data(sym)
        if raw_df.empty or len(raw_df) < 55:
            continue

        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        n = len(df)
        total_bars += n

        # State tracking for confirmation windows
        pending_bull_ema = None
        pending_bull_macd = None
        pending_bear_ema = None
        pending_bear_macd = None

        for i in range(26, n):
            c_bar = df.iloc[i]
            p_bar = df.iloc[i - 1]
            c_time = df.index[i]
            c_close = float(c_bar["close"])
            c_open = float(c_bar["open"])
            c_high = float(c_bar["high"])
            c_low = float(c_bar["low"])
            c_atr = float(c_bar.get("atr14", 0.0))

            # 1. EMA Crosses
            is_bull_ema = (float(p_bar["ema9"]) <= float(p_bar["ema26"])) and (float(c_bar["ema9"]) > float(c_bar["ema26"]))
            if is_bull_ema:
                pending_bull_ema = {"idx": i, "time": c_time, "price": c_close}

            is_bear_ema = (float(p_bar["ema9"]) >= float(p_bar["ema26"])) and (float(c_bar["ema9"]) < float(c_bar["ema26"]))
            if is_bear_ema:
                pending_bear_ema = {"idx": i, "time": c_time, "price": c_close}

            # 2. MACD Crosses
            is_bull_macd = (float(p_bar["macd"]) <= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) > float(c_bar["macd_signal"]))
            if is_bull_macd:
                pending_bull_macd = {"idx": i, "time": c_time, "price": c_close}

            is_bear_macd = (float(p_bar["macd"]) >= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) < float(c_bar["macd_signal"]))
            if is_bear_macd:
                pending_bear_macd = {"idx": i, "time": c_time, "price": c_close}

            # 3. Confirmation check for LONG
            confirmed_long = False
            if is_bull_ema and pending_bull_macd is not None:
                sep = i - pending_bull_macd["idx"]
                if 0 <= sep <= 2:
                    confirmed_long = True

            if not confirmed_long and is_bull_macd and pending_bull_ema is not None:
                sep = i - pending_bull_ema["idx"]
                if 0 <= sep <= 2:
                    confirmed_long = True

            # 4. Confirmation check for SHORT
            confirmed_short = False
            if is_bear_ema and pending_bear_macd is not None:
                sep = i - pending_bear_macd["idx"]
                if 0 <= sep <= 2:
                    confirmed_short = True

            if not confirmed_short and is_bear_macd and pending_bear_ema is not None:
                sep = i - pending_bear_ema["idx"]
                if 0 <= sep <= 2:
                    confirmed_short = True

            # Shared filters
            prior_rvol = float(c_bar.get("rvol_prior", 1.0))
            daily_close = float(c_bar.get("daily_close", c_close))
            daily_ema50 = float(c_bar.get("daily_ema_50", 0.0))
            rvol_pass = (prior_rvol >= 0.80)

            # Slices up to current completed bar i for HA filter (strictly lookahead-free)
            df_ha_slice = df_ha.iloc[: i + 1]

            # Forward metrics evaluation helper
            def calc_forward_metrics(direction: str):
                f1 = float(df.iloc[i + 1]["close"]) if i + 1 < n else c_close
                f3 = float(df.iloc[i + 3]["close"]) if i + 3 < n else c_close
                f6 = float(df.iloc[i + 6]["close"]) if i + 6 < n else c_close
                f12 = float(df.iloc[min(i + 12, n - 1)]["close"])

                forward_slice = df.iloc[i + 1 : min(i + FORWARD_WINDOW + 1, n)]

                if direction == "LONG":
                    ret_1h = ((f1 - c_close) / c_close) * 100.0
                    ret_3h = ((f3 - c_close) / c_close) * 100.0
                    ret_6h = ((f6 - c_close) / c_close) * 100.0
                    ret_12h = ((f12 - c_close) / c_close) * 100.0

                    if not forward_slice.empty:
                        max_hi = float(forward_slice["high"].max())
                        min_lo = float(forward_slice["low"].min())
                        mfe_pct = ((max_hi - c_close) / c_close) * 100.0
                        mae_pct = ((min_lo - c_close) / c_close) * 100.0
                    else:
                        mfe_pct = 0.0
                        mae_pct = 0.0

                    # Follow-through: made at least +1.0% MFE and finished 6H positive
                    follow_through = (mfe_pct >= 1.0) and (ret_6h > 0)
                    # False breakout: MAE breached -1.5% while MFE never reached +0.75%
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)
                    # Directional success: positive return at 6H
                    dir_success = (ret_6h > 0)

                    # Simulated trade
                    exit_reason = f"TIME_EXIT_{FORWARD_WINDOW}H"
                    raw_pnl = ret_12h
                    for step_idx in range(len(forward_slice)):
                        bar_hi = float(forward_slice.iloc[step_idx]["high"])
                        bar_lo = float(forward_slice.iloc[step_idx]["low"])
                        if bar_lo <= c_close * (1.0 - CATASTROPHE_SL_PCT / 100.0):
                            exit_reason = "STOP_LOSS"
                            raw_pnl = -CATASTROPHE_SL_PCT
                            break
                        if bar_hi >= c_close * (1.0 + SWING_TP_PCT / 100.0):
                            exit_reason = "TARGET_HIT"
                            raw_pnl = SWING_TP_PCT
                            break

                else:  # SHORT
                    ret_1h = ((c_close - f1) / c_close) * 100.0
                    ret_3h = ((c_close - f3) / c_close) * 100.0
                    ret_6h = ((c_close - f6) / c_close) * 100.0
                    ret_12h = ((c_close - f12) / c_close) * 100.0

                    if not forward_slice.empty:
                        max_hi = float(forward_slice["high"].max())
                        min_lo = float(forward_slice["low"].min())
                        mfe_pct = ((c_close - min_lo) / c_close) * 100.0
                        mae_pct = ((c_close - max_hi) / c_close) * 100.0
                    else:
                        mfe_pct = 0.0
                        mae_pct = 0.0

                    # Follow-through for SHORT
                    follow_through = (mfe_pct >= 1.0) and (ret_6h > 0)
                    # False breakdown for SHORT
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)
                    # Directional success
                    dir_success = (ret_6h > 0)

                    # Simulated trade for SHORT
                    exit_reason = f"TIME_EXIT_{FORWARD_WINDOW}H"
                    raw_pnl = ret_12h
                    for step_idx in range(len(forward_slice)):
                        bar_hi = float(forward_slice.iloc[step_idx]["high"])
                        bar_lo = float(forward_slice.iloc[step_idx]["low"])
                        if bar_hi >= c_close * (1.0 + CATASTROPHE_SL_PCT / 100.0):
                            exit_reason = "STOP_LOSS"
                            raw_pnl = -CATASTROPHE_SL_PCT
                            break
                        if bar_lo <= c_close * (1.0 - SWING_TP_PCT / 100.0):
                            exit_reason = "TARGET_HIT"
                            raw_pnl = SWING_TP_PCT
                            break

                net_pnl = raw_pnl - FRICTION_PCT

                return {
                    "symbol": sym, "time": str(c_time), "direction": direction,
                    "ret_1h": ret_1h, "ret_3h": ret_3h, "ret_6h": ret_6h, "ret_12h": ret_12h,
                    "mfe_pct": mfe_pct, "mae_pct": mae_pct,
                    "dir_success": dir_success,
                    "follow_through": follow_through,
                    "false_breakout": false_breakout,
                    "net_pnl": net_pnl,
                    "is_win": net_pnl > 0,
                    "exit_reason": exit_reason,
                }

            # Evaluate LONG signals
            if confirmed_long:
                pending_bull_ema = None
                pending_bull_macd = None
                regime_long = (daily_close > daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_long:
                    trade_long = calc_forward_metrics("LONG")

                    # 1. Baseline
                    results["baseline"]["LONG"].append(trade_long)

                    # Filter flags
                    # Candle Quality: close > open, range >= 0.25 ATR, CLV >= 0.40
                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close > c_open) and min_rng_pass and (clv >= 0.40)

                    # Rejection Wick: upper wick <= 50% of range
                    upper_wick = c_high - c_close
                    upper_wick_ratio = upper_wick / c_range if c_range > 0 else 0.0
                    rw_pass = (upper_wick_ratio <= 0.50)

                    # HA Filters
                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                    # Variant A: CQ
                    if cq_pass:
                        results["variant_a_cq"]["LONG"].append(trade_long)

                    # Variant B: HA-1
                    if ha1_pass:
                        results["variant_b_ha1"]["LONG"].append(trade_long)

                    # Variant C: HA-2
                    if ha2_pass:
                        results["variant_c_ha2"]["LONG"].append(trade_long)

                    # Variant D: CQ + HA-1
                    if cq_pass and ha1_pass:
                        results["variant_d_cq_ha1"]["LONG"].append(trade_long)

                    # Variant E: CQ + HA-2
                    if cq_pass and ha2_pass:
                        results["variant_e_cq_ha2"]["LONG"].append(trade_long)

                    # Variant F: CQ + RW + HA-1
                    if cq_pass and rw_pass and ha1_pass:
                        results["variant_f_cq_rw_ha1"]["LONG"].append(trade_long)

                    # Variant G: CQ + RW + HA-2
                    if cq_pass and rw_pass and ha2_pass:
                        results["variant_g_cq_rw_ha2"]["LONG"].append(trade_long)

            # Evaluate SHORT signals
            if confirmed_short:
                pending_bear_ema = None
                pending_bear_macd = None
                regime_short = (daily_close < daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_short:
                    trade_short = calc_forward_metrics("SHORT")

                    # 1. Baseline
                    results["baseline"]["SHORT"].append(trade_short)

                    # Filter flags
                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close < c_open) and min_rng_pass and (clv <= 0.60)

                    # Rejection Wick: lower wick <= 50% of range
                    lower_wick = c_close - c_low
                    lower_wick_ratio = lower_wick / c_range if c_range > 0 else 0.0
                    rw_pass = (lower_wick_ratio <= 0.50)

                    # HA Filters
                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                    # Variant A: CQ
                    if cq_pass:
                        results["variant_a_cq"]["SHORT"].append(trade_short)

                    # Variant B: HA-1
                    if ha1_pass:
                        results["variant_b_ha1"]["SHORT"].append(trade_short)

                    # Variant C: HA-2
                    if ha2_pass:
                        results["variant_c_ha2"]["SHORT"].append(trade_short)

                    # Variant D: CQ + HA-1
                    if cq_pass and ha1_pass:
                        results["variant_d_cq_ha1"]["SHORT"].append(trade_short)

                    # Variant E: CQ + HA-2
                    if cq_pass and ha2_pass:
                        results["variant_e_cq_ha2"]["SHORT"].append(trade_short)

                    # Variant F: CQ + RW + HA-1
                    if cq_pass and rw_pass and ha1_pass:
                        results["variant_f_cq_rw_ha1"]["SHORT"].append(trade_short)

                    # Variant G: CQ + RW + HA-2
                    if cq_pass and rw_pass and ha2_pass:
                        results["variant_g_cq_rw_ha2"]["SHORT"].append(trade_short)

    print(f"Historical simulation complete across {total_bars} completed hourly candles.")
    return results


def summarize_variant(trades_list: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades_list:
        return {
            "count": 0, "win_rate": 0.0, "dir_success_rate": 0.0,
            "follow_through_rate": 0.0, "false_breakout_rate": 0.0,
            "avg_mfe": 0.0, "avg_mae": 0.0,
            "ret_1h": 0.0, "ret_3h": 0.0, "ret_6h": 0.0, "ret_12h": 0.0,
            "net_pnl": 0.0, "profit_factor": 0.0
        }

    df = pd.DataFrame(trades_list)
    count = len(df)
    wins = df[df["is_win"]]
    losses = df[~df["is_win"]]

    win_rate = (len(wins) / count) * 100.0
    dir_success = (df["dir_success"].sum() / count) * 100.0
    ft_rate = (df["follow_through"].sum() / count) * 100.0
    fb_rate = (df["false_breakout"].sum() / count) * 100.0

    avg_mfe = float(df["mfe_pct"].mean())
    avg_mae = float(df["mae_pct"].mean())
    ret_1h = float(df["ret_1h"].mean())
    ret_3h = float(df["ret_3h"].mean())
    ret_6h = float(df["ret_6h"].mean())
    ret_12h = float(df["ret_12h"].mean())

    net_pnl = float(df["net_pnl"].sum())
    gross_win = float(wins["net_pnl"].sum()) if not wins.empty else 0.0
    gross_loss = abs(float(losses["net_pnl"].sum())) if not losses.empty else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    return {
        "count": count,
        "win_rate": round(win_rate, 2),
        "dir_success_rate": round(dir_success, 2),
        "follow_through_rate": round(ft_rate, 2),
        "false_breakout_rate": round(fb_rate, 2),
        "avg_mfe": round(avg_mfe, 2),
        "avg_mae": round(avg_mae, 2),
        "ret_1h": round(ret_1h, 2),
        "ret_3h": round(ret_3h, 2),
        "ret_6h": round(ret_6h, 2),
        "ret_12h": round(ret_12h, 2),
        "net_pnl": round(net_pnl, 2),
        "profit_factor": round(pf, 2),
    }


def main():
    raw_results = run_8_variant_comparison()

    variants = [
        "baseline",
        "variant_a_cq",
        "variant_b_ha1",
        "variant_c_ha2",
        "variant_d_cq_ha1",
        "variant_e_cq_ha2",
        "variant_f_cq_rw_ha1",
        "variant_g_cq_rw_ha2",
    ]

    summary = {}
    for var in variants:
        summary[var] = {
            "LONG": summarize_variant(raw_results[var]["LONG"]),
            "SHORT": summarize_variant(raw_results[var]["SHORT"]),
            "OVERALL": summarize_variant(raw_results[var]["LONG"] + raw_results[var]["SHORT"]),
        }

    # Print Formatted Comparison Tables
    print("\n" + "=" * 130)
    print("9/26 EMA CROSS: 8-VARIANT HISTORICAL PERFORMANCE MATRIX (2023 - 2026)")
    print("=" * 130)

    var_labels = {
        "baseline": "Baseline",
        "variant_a_cq": "A: CQ",
        "variant_b_ha1": "B: HA-1",
        "variant_c_ha2": "C: HA-2",
        "variant_d_cq_ha1": "D: CQ+HA1",
        "variant_e_cq_ha2": "E: CQ+HA2",
        "variant_f_cq_rw_ha1": "F: CQ+RW+HA1",
        "variant_g_cq_rw_ha2": "G: CQ+RW+HA2",
    }

    for direction in ["LONG", "SHORT", "OVERALL"]:
        dir_title = (
            "🟢 BULLISH SIGNALS (LONG)" if direction == "LONG"
            else ("🔴 BEARISH SIGNALS (SHORT)" if direction == "SHORT"
                  else "⚡ OVERALL PORTFOLIO (LONG + SHORT)")
        )
        print(f"\n{dir_title}")
        print("-" * 130)
        hdr = f"{'Metric':<24} | " + " | ".join(f"{var_labels[v]:<10}" for v in variants)
        print(hdr)
        print("-" * 130)

        metrics = [
            ("Total Signals", "count", "{:d}"),
            ("Win Rate (%)", "win_rate", "{:.2f}%"),
            ("Dir Success (6H>0)", "dir_success_rate", "{:.2f}%"),
            ("Follow-Through (%)", "follow_through_rate", "{:.2f}%"),
            ("False Breakout (%)", "false_breakout_rate", "{:.2f}%"),
            ("Avg MFE (%)", "avg_mfe", "{:+.2f}%"),
            ("Avg MAE (%)", "avg_mae", "{:+.2f}%"),
            ("Avg 1H Return (%)", "ret_1h", "{:+.2f}%"),
            ("Avg 3H Return (%)", "ret_3h", "{:+.2f}%"),
            ("Avg 6H Return (%)", "ret_6h", "{:+.2f}%"),
            ("Avg 12H Return (%)", "ret_12h", "{:+.2f}%"),
            ("Net PnL (%)", "net_pnl", "{:+.2f}%"),
            ("Profit Factor", "profit_factor", "{:.2f}"),
        ]

        for label, key, fmt in metrics:
            row_vals = []
            for v in variants:
                val = summary[v][direction][key]
                if key == "count":
                    formatted_val = f"{int(val):<10d}"
                else:
                    formatted_val = f"{val:<10.2f}"
                row_vals.append(formatted_val)
            print(f"{label:<24} | " + " | ".join(row_vals))
        print("-" * 130)

    # Save structured results
    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_9_26_ha_variants.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"\n✅ Structured comparison metrics saved to {out_file}")


if __name__ == "__main__":
    main()
