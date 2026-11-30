"""
================================================================================
9/26 EMA CROSS: THREE-WAY HISTORICAL FILTER COMPARISON ENGINE
================================================================================
Compares:
  Variant 1: ORIGINAL (Baseline EMA 9/26 + MACD + RVOL >= 0.8 + Daily EMA 50)
  Variant 2: CANDLE_QUALITY_ONLY (Baseline + Direction + Range >= 0.25 ATR + CLV)
  Variant 3: COMBINED_FILTER (Candle Quality + Rejection Wick <= 50%)

Evaluates across 31 Liquid Stock Futures on 1H Completed Bars (2023-2026).
Reports Bullish and Bearish results separately with:
  - Total Signals
  - Win Rate (%)
  - Follow-Through Rate (%)
  - False Breakout Rate (%)
  - Average MFE (%) & Average MAE (%)
  - Forward Returns (1H, 3H, 5H, 10H)
  - Net Simulated PnL (%) & Profit Factor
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

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import calculate_indicators

FRICTION_PCT = 0.07  # 0.07% round-trip friction
SWING_TP_PCT = 2.00  # +2.00% benchmark target
CATASTROPHE_SL_PCT = 6.00  # -6.00% stop loss


def run_filter_comparison() -> Dict[str, Any]:
    provider = DataProvider()
    symbols = DEFAULT_31_UNIVERSE

    print(f"Loading 3-year hourly data across {len(symbols)} liquid NFO stock futures...")

    # Data collection per variant & direction
    # Variants: 'original', 'candle_quality', 'combined'
    # Directions: 'LONG', 'SHORT'
    results = {
        "original": {"LONG": [], "SHORT": []},
        "candle_quality": {"LONG": [], "SHORT": []},
        "combined": {"LONG": [], "SHORT": []},
    }

    total_bars = 0

    for sym in symbols:
        raw_df = provider.get_hourly_data(sym)
        if raw_df.empty or len(raw_df) < 55:
            continue

        df = calculate_indicators(raw_df)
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

            # Candle Quality calculations
            c_range = c_high - c_low
            min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
            clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
            upper_wick_ratio = (c_high - c_close) / c_range if c_range > 0 else 0.0
            lower_wick_ratio = (c_close - c_low) / c_range if c_range > 0 else 0.0

            # Forward metrics evaluation helper
            def calc_forward_metrics(direction: str):
                f1 = float(df.iloc[i + 1]["close"]) if i + 1 < n else c_close
                f3 = float(df.iloc[i + 3]["close"]) if i + 3 < n else c_close
                f5 = float(df.iloc[i + 5]["close"]) if i + 5 < n else c_close
                f10 = float(df.iloc[min(i + 10, n - 1)]["close"])

                forward_slice = df.iloc[i + 1 : min(i + 11, n)]

                if direction == "LONG":
                    ret_1h = ((f1 - c_close) / c_close) * 100.0
                    ret_3h = ((f3 - c_close) / c_close) * 100.0
                    ret_5h = ((f5 - c_close) / c_close) * 100.0
                    ret_10h = ((f10 - c_close) / c_close) * 100.0

                    if not forward_slice.empty:
                        max_hi = float(forward_slice["high"].max())
                        min_lo = float(forward_slice["low"].min())
                        mfe_pct = ((max_hi - c_close) / c_close) * 100.0
                        mae_pct = ((min_lo - c_close) / c_close) * 100.0
                    else:
                        mfe_pct = 0.0
                        mae_pct = 0.0

                    # Follow-through: made at least +1.0% MFE and finished 5H positive
                    follow_through = (mfe_pct >= 1.0) and (ret_5h > 0)
                    # False breakout: MAE breached -1.5% while MFE never reached +0.75%
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)

                    # Simulated trade
                    exit_reason = "TIME_EXIT_10H"
                    raw_pnl = ret_10h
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
                    ret_5h = ((c_close - f5) / c_close) * 100.0
                    ret_10h = ((c_close - f10) / c_close) * 100.0

                    if not forward_slice.empty:
                        max_hi = float(forward_slice["high"].max())
                        min_lo = float(forward_slice["low"].min())
                        mfe_pct = ((c_close - min_lo) / c_close) * 100.0
                        mae_pct = ((c_close - max_hi) / c_close) * 100.0
                    else:
                        mfe_pct = 0.0
                        mae_pct = 0.0

                    # Follow-through for SHORT
                    follow_through = (mfe_pct >= 1.0) and (ret_5h > 0)
                    # False breakdown for SHORT
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)

                    # Simulated trade for SHORT
                    exit_reason = "TIME_EXIT_10H"
                    raw_pnl = ret_10h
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
                    "symbol": sym, "time": c_time, "direction": direction,
                    "ret_1h": ret_1h, "ret_3h": ret_3h, "ret_5h": ret_5h, "ret_10h": ret_10h,
                    "mfe_pct": mfe_pct, "mae_pct": mae_pct,
                    "follow_through": follow_through,
                    "false_breakout": false_breakout,
                    "net_pnl": net_pnl,
                    "is_win": net_pnl > 0,
                }

                # Evaluate LONG signals
            if confirmed_long:
                pending_bull_ema = None
                pending_bull_macd = None
                regime_long = (daily_close > daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_long:
                    trade_long = calc_forward_metrics("LONG")
                    # Variant 1: Original
                    results["original"]["LONG"].append(trade_long)

                    # Variant 2: Candle Quality Only (Bullish candle, range >= 0.25 ATR, CLV >= 0.40)
                    is_bull_candle = c_close > c_open
                    cq_long_pass = is_bull_candle and min_rng_pass and (clv >= 0.40)
                    if cq_long_pass:
                        results["candle_quality"]["LONG"].append(trade_long)

                    # Variant 3: Combined (+ upper wick <= 50%)
                    combined_long_pass = cq_long_pass and (upper_wick_ratio <= 0.50)
                    if combined_long_pass:
                        results["combined"]["LONG"].append(trade_long)

            # Evaluate SHORT signals
            if confirmed_short:
                pending_bear_ema = None
                pending_bear_macd = None
                regime_short = (daily_close < daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_short:
                    trade_short = calc_forward_metrics("SHORT")
                    # Variant 1: Original
                    results["original"]["SHORT"].append(trade_short)

                    # Variant 2: Candle Quality Only (Bearish candle, range >= 0.25 ATR, CLV <= 0.60)
                    is_bear_candle = c_close < c_open
                    cq_short_pass = is_bear_candle and min_rng_pass and (clv <= 0.60)
                    if cq_short_pass:
                        results["candle_quality"]["SHORT"].append(trade_short)

                    # Variant 3: Combined (+ lower wick <= 50%)
                    combined_short_pass = cq_short_pass and (lower_wick_ratio <= 0.50)
                    if combined_short_pass:
                        results["combined"]["SHORT"].append(trade_short)

    print(f"Historical simulation complete across {total_bars} completed hourly candles.")
    return results


def summarize_variant(trades_list: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades_list:
        return {
            "count": 0, "win_rate": 0.0, "follow_through_rate": 0.0, "false_breakout_rate": 0.0,
            "avg_mfe": 0.0, "avg_mae": 0.0, "ret_1h": 0.0, "ret_3h": 0.0, "ret_5h": 0.0, "ret_10h": 0.0,
            "net_pnl": 0.0, "profit_factor": 0.0
        }

    df = pd.DataFrame(trades_list)
    count = len(df)
    wins = df[df["is_win"]]
    losses = df[~df["is_win"]]

    win_rate = (len(wins) / count) * 100.0
    ft_rate = (df["follow_through"].sum() / count) * 100.0
    fb_rate = (df["false_breakout"].sum() / count) * 100.0

    avg_mfe = float(df["mfe_pct"].mean())
    avg_mae = float(df["mae_pct"].mean())
    ret_1h = float(df["ret_1h"].mean())
    ret_3h = float(df["ret_3h"].mean())
    ret_5h = float(df["ret_5h"].mean())
    ret_10h = float(df["ret_10h"].mean())

    net_pnl = float(df["net_pnl"].sum())
    gross_win = float(wins["net_pnl"].sum()) if not wins.empty else 0.0
    gross_loss = abs(float(losses["net_pnl"].sum())) if not losses.empty else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    return {
        "count": count,
        "win_rate": round(win_rate, 2),
        "follow_through_rate": round(ft_rate, 2),
        "false_breakout_rate": round(fb_rate, 2),
        "avg_mfe": round(avg_mfe, 2),
        "avg_mae": round(avg_mae, 2),
        "ret_1h": round(ret_1h, 2),
        "ret_3h": round(ret_3h, 2),
        "ret_5h": round(ret_5h, 2),
        "ret_10h": round(ret_10h, 2),
        "net_pnl": round(net_pnl, 2),
        "profit_factor": round(pf, 2),
    }


def main():
    raw_results = run_filter_comparison()

    summary = {}
    for var in ["original", "candle_quality", "combined"]:
        summary[var] = {
            "LONG": summarize_variant(raw_results[var]["LONG"]),
            "SHORT": summarize_variant(raw_results[var]["SHORT"]),
            "OVERALL": summarize_variant(raw_results[var]["LONG"] + raw_results[var]["SHORT"]),
        }

    # Print Formatted Comparison Table
    print("\n" + "=" * 95)
    print("9/26 EMA CROSS: THREE-WAY HISTORICAL COMPARISON (2023 - 2026)")
    print("=" * 95)

    for direction in ["LONG", "SHORT", "OVERALL"]:
        dir_title = "🟢 BULLISH SIGNALS (LONG)" if direction == "LONG" else ("🔴 BEARISH SIGNALS (SHORT)" if direction == "SHORT" else "⚡ OVERALL PORTFOLIO (LONG + SHORT)")
        print(f"\n{dir_title}")
        print("-" * 95)
        print(f"{'Metric':<25} | {'Variant 1: Original':<20} | {'Variant 2: Candle Q':<20} | {'Variant 3: Combined':<20}")
        print("-" * 95)
        v1 = summary["original"][direction]
        v2 = summary["candle_quality"][direction]
        v3 = summary["combined"][direction]

        print(f"{'Total Signals':<25} | {v1['count']:<20} | {v2['count']:<20} | {v3['count']:<20}")
        print(f"{'Win Rate (%)':<25} | {v1['win_rate']:<20.2f} | {v2['win_rate']:<20.2f} | {v3['win_rate']:<20.2f}")
        print(f"{'Follow-Through Rate (%)':<25} | {v1['follow_through_rate']:<20.2f} | {v2['follow_through_rate']:<20.2f} | {v3['follow_through_rate']:<20.2f}")
        print(f"{'False Breakout Rate (%)':<25} | {v1['false_breakout_rate']:<20.2f} | {v2['false_breakout_rate']:<20.2f} | {v3['false_breakout_rate']:<20.2f}")
        print(f"{'Average MFE (%)':<25} | {v1['avg_mfe']:<20.2f} | {v2['avg_mfe']:<20.2f} | {v3['avg_mfe']:<20.2f}")
        print(f"{'Average MAE (%)':<25} | {v1['avg_mae']:<20.2f} | {v2['avg_mae']:<20.2f} | {v3['avg_mae']:<20.2f}")
        print(f"{'Avg 3H Forward Return':<25} | {v1['ret_3h']:<+20.2f} | {v2['ret_3h']:<+20.2f} | {v3['ret_3h']:<+20.2f}")
        print(f"{'Avg 5H Forward Return':<25} | {v1['ret_5h']:<+20.2f} | {v2['ret_5h']:<+20.2f} | {v3['ret_5h']:<+20.2f}")
        print(f"{'Avg 10H Forward Return':<25} | {v1['ret_10h']:<+20.2f} | {v2['ret_10h']:<+20.2f} | {v3['ret_10h']:<+20.2f}")
        print(f"{'Net Simulated PnL (%)':<25} | {v1['net_pnl']:<+20.2f} | {v2['net_pnl']:<+20.2f} | {v3['net_pnl']:<+20.2f}")
        print(f"{'Profit Factor':<25} | {v1['profit_factor']:<20.2f} | {v2['profit_factor']:<20.2f} | {v3['profit_factor']:<20.2f}")
        print("-" * 95)

    # Save structured results
    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_9_26_filter_comparison.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"\n✅ Structured comparison metrics saved to {out_file}")


if __name__ == "__main__":
    main()
