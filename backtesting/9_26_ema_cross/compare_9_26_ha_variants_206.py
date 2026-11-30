"""
================================================================================
9/26 EMA CROSS: 206-INSTRUMENT HEIKIN-ASHI & CANDLE QUALITY HISTORICAL ENGINE
================================================================================
Evaluates all 206 NFO Stock Futures across 1,015,171 completed 1H bars (2023-2026).
Compares all 8 strategy variants:
  1. Baseline (Original EMA 9/26 + MACD + RVOL >= 0.80 + Daily EMA 50)
  2. Variant A: CQ (Candle Quality: CLV, Range >= 0.25 ATR)
  3. Variant B: HA-1 (1-Candle Heikin-Ashi Confirmation)
  4. Variant C: HA-2 (2-Candle Heikin-Ashi Confirmation)
  5. Variant D: CQ + HA-1
  6. Variant E: CQ + HA-2
  7. Variant F: CQ + RW + HA-1 (Rejection Wick <= 50%)
  8. Variant G: CQ + RW + HA-2 (Rejection Wick <= 50%)

Reports performance separately for:
  - FULL_206_UNIVERSE
  - CORE_31_SUBSET
  - EXPANDED_175_SUBSET
  - LONG vs SHORT vs OVERALL
  - Per-Instrument performance breakdowns
  - Rejected-signal outcomes
  - Maximum Drawdown analysis
================================================================================
"""

import sys
import json
import time
from pathlib import Path
from typing import Dict, List, Tuple, Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backtesting/9_26_ema_cross"))
sys.path.insert(0, str(REPO_ROOT))

import importlib
scanner_mod = importlib.import_module("9_26_ema_cross")
DEFAULT_31_UNIVERSE = set(scanner_mod.DEFAULT_31_UNIVERSE)

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    NFO_UNIVERSE,
    calculate_indicators,
    compute_heikin_ashi,
    evaluate_heikin_ashi_filter,
)

DATA_DIR = REPO_ROOT / "backtesting/9_26_ema_cross/data"
FRICTION_PCT = 0.07       # 0.07% round-trip friction
SWING_TP_PCT = 2.00       # +2.00% benchmark target
CATASTROPHE_SL_PCT = 6.00 # -6.00% catastrophe stop loss
FORWARD_WINDOW = 12       # 12 hours forward evaluation


def load_all_206_data() -> Dict[str, pd.DataFrame]:
    """Loads cleaned 1H OHLCV data for all 206 instruments from local parquets."""
    data_map = {}
    print(f"Loading hourly completed bars for all {len(NFO_UNIVERSE)} NFO instruments...")
    
    for sym in NFO_UNIVERSE:
        p = DATA_DIR / f"{sym}_1h.parquet"
        if p.exists():
            try:
                df = pd.read_parquet(p)
                if len(df) >= 55:
                    data_map[sym] = df
            except Exception:
                pass
                
    print(f"Successfully loaded {len(data_map)} / {len(NFO_UNIVERSE)} instruments into memory.")
    return data_map


def compute_max_drawdown(trades: List[Dict[str, Any]]) -> float:
    """Calculates chronological maximum drawdown percentage from sequential trades."""
    if not trades:
        return 0.0
    sorted_trades = sorted(trades, key=lambda x: str(x.get("time", "")))
    pnl_series = [t["net_pnl"] for t in sorted_trades]
    equity_curve = np.cumsum(pnl_series)
    peak = -np.inf
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd
    return round(float(max_dd), 2)


def summarize_variant(trades_list: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Computes comprehensive quantitative performance statistics for a trade group."""
    if not trades_list:
        return {
            "count": 0, "win_rate": 0.0, "dir_success_rate": 0.0,
            "follow_through_rate": 0.0, "false_breakout_rate": 0.0,
            "avg_mfe": 0.0, "avg_mae": 0.0,
            "ret_1h": 0.0, "ret_3h": 0.0, "ret_6h": 0.0, "ret_12h": 0.0,
            "gross_pnl": 0.0, "net_pnl": 0.0, "max_drawdown": 0.0,
            "profit_factor": 0.0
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

    raw_pnl = float(df["raw_pnl"].sum())
    net_pnl = float(df["net_pnl"].sum())
    gross_win = float(wins["net_pnl"].sum()) if not wins.empty else 0.0
    gross_loss = abs(float(losses["net_pnl"].sum())) if not losses.empty else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
    max_dd = compute_max_drawdown(trades_list)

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
        "gross_pnl": round(raw_pnl, 2),
        "net_pnl": round(net_pnl, 2),
        "max_drawdown": max_dd,
        "profit_factor": round(pf, 2),
    }


def run_206_simulation():
    data_map = load_all_206_data()
    symbols = sorted(list(data_map.keys()))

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

    # Global trades storage per variant
    trades_by_var: Dict[str, List[Dict[str, Any]]] = {v: [] for v in variants}
    per_symbol_summary: Dict[str, Dict[str, Any]] = {}
    total_evaluated_bars = 0
    t0 = time.time()

    for idx, sym in enumerate(symbols, 1):
        raw_df = data_map[sym]
        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        n = len(df)
        total_evaluated_bars += n

        pending_bull_ema = None
        pending_bull_macd = None
        pending_bear_ema = None
        pending_bear_macd = None

        sym_trades: Dict[str, List[Dict[str, Any]]] = {v: [] for v in variants}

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

                    follow_through = (mfe_pct >= 1.0) and (ret_6h > 0)
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)
                    dir_success = (ret_6h > 0)

                    raw_pnl = ret_12h
                    for step_idx in range(len(forward_slice)):
                        bar_lo = float(forward_slice.iloc[step_idx]["low"])
                        bar_hi = float(forward_slice.iloc[step_idx]["high"])
                        if bar_lo <= c_close * (1.0 - CATASTROPHE_SL_PCT / 100.0):
                            raw_pnl = -CATASTROPHE_SL_PCT
                            break
                        if bar_hi >= c_close * (1.0 + SWING_TP_PCT / 100.0):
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

                    follow_through = (mfe_pct >= 1.0) and (ret_6h > 0)
                    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)
                    dir_success = (ret_6h > 0)

                    raw_pnl = ret_12h
                    for step_idx in range(len(forward_slice)):
                        bar_hi = float(forward_slice.iloc[step_idx]["high"])
                        bar_lo = float(forward_slice.iloc[step_idx]["low"])
                        if bar_hi >= c_close * (1.0 + CATASTROPHE_SL_PCT / 100.0):
                            raw_pnl = -CATASTROPHE_SL_PCT
                            break
                        if bar_lo <= c_close * (1.0 - SWING_TP_PCT / 100.0):
                            raw_pnl = SWING_TP_PCT
                            break

                net_pnl = raw_pnl - FRICTION_PCT

                return {
                    "symbol": sym,
                    "is_in_31": sym in DEFAULT_31_UNIVERSE,
                    "time": str(c_time),
                    "direction": direction,
                    "ret_1h": ret_1h, "ret_3h": ret_3h, "ret_6h": ret_6h, "ret_12h": ret_12h,
                    "mfe_pct": mfe_pct, "mae_pct": mae_pct,
                    "dir_success": dir_success,
                    "follow_through": follow_through,
                    "false_breakout": false_breakout,
                    "raw_pnl": raw_pnl,
                    "net_pnl": net_pnl,
                    "is_win": net_pnl > 0,
                }

            # Evaluate LONG
            if confirmed_long:
                pending_bull_ema = None
                pending_bull_macd = None
                regime_long = (daily_close > daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_long:
                    trade_long = calc_forward_metrics("LONG")
                    trades_by_var["baseline"].append(trade_long)
                    sym_trades["baseline"].append(trade_long)

                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close > c_open) and min_rng_pass and (clv >= 0.40)

                    upper_wick = c_high - c_close
                    upper_wick_ratio = upper_wick / c_range if c_range > 0 else 0.0
                    rw_pass = (upper_wick_ratio <= 0.50)

                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                    if cq_pass:
                        trades_by_var["variant_a_cq"].append(trade_long)
                        sym_trades["variant_a_cq"].append(trade_long)
                    if ha1_pass:
                        trades_by_var["variant_b_ha1"].append(trade_long)
                        sym_trades["variant_b_ha1"].append(trade_long)
                    if ha2_pass:
                        trades_by_var["variant_c_ha2"].append(trade_long)
                        sym_trades["variant_c_ha2"].append(trade_long)
                    if cq_pass and ha1_pass:
                        trades_by_var["variant_d_cq_ha1"].append(trade_long)
                        sym_trades["variant_d_cq_ha1"].append(trade_long)
                    if cq_pass and ha2_pass:
                        trades_by_var["variant_e_cq_ha2"].append(trade_long)
                        sym_trades["variant_e_cq_ha2"].append(trade_long)
                    if cq_pass and rw_pass and ha1_pass:
                        trades_by_var["variant_f_cq_rw_ha1"].append(trade_long)
                        sym_trades["variant_f_cq_rw_ha1"].append(trade_long)
                    if cq_pass and rw_pass and ha2_pass:
                        trades_by_var["variant_g_cq_rw_ha2"].append(trade_long)
                        sym_trades["variant_g_cq_rw_ha2"].append(trade_long)

            # Evaluate SHORT
            if confirmed_short:
                pending_bear_ema = None
                pending_bear_macd = None
                regime_short = (daily_close < daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_short:
                    trade_short = calc_forward_metrics("SHORT")
                    trades_by_var["baseline"].append(trade_short)
                    sym_trades["baseline"].append(trade_short)

                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close < c_open) and min_rng_pass and (clv <= 0.60)

                    lower_wick = c_close - c_low
                    lower_wick_ratio = lower_wick / c_range if c_range > 0 else 0.0
                    rw_pass = (lower_wick_ratio <= 0.50)

                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                    if cq_pass:
                        trades_by_var["variant_a_cq"].append(trade_short)
                        sym_trades["variant_a_cq"].append(trade_short)
                    if ha1_pass:
                        trades_by_var["variant_b_ha1"].append(trade_short)
                        sym_trades["variant_b_ha1"].append(trade_short)
                    if ha2_pass:
                        trades_by_var["variant_c_ha2"].append(trade_short)
                        sym_trades["variant_c_ha2"].append(trade_short)
                    if cq_pass and ha1_pass:
                        trades_by_var["variant_d_cq_ha1"].append(trade_short)
                        sym_trades["variant_d_cq_ha1"].append(trade_short)
                    if cq_pass and ha2_pass:
                        trades_by_var["variant_e_cq_ha2"].append(trade_short)
                        sym_trades["variant_e_cq_ha2"].append(trade_short)
                    if cq_pass and rw_pass and ha1_pass:
                        trades_by_var["variant_f_cq_rw_ha1"].append(trade_short)
                        sym_trades["variant_f_cq_rw_ha1"].append(trade_short)
                    if cq_pass and rw_pass and ha2_pass:
                        trades_by_var["variant_g_cq_rw_ha2"].append(trade_short)
                        sym_trades["variant_g_cq_rw_ha2"].append(trade_short)

        per_symbol_summary[sym] = {
            "baseline_count": len(sym_trades["baseline"]),
            "variant_g_count": len(sym_trades["variant_g_cq_rw_ha2"]),
            "baseline_net_pnl": round(float(sum(t["net_pnl"] for t in sym_trades["baseline"])), 2) if sym_trades["baseline"] else 0.0,
            "variant_g_net_pnl": round(float(sum(t["net_pnl"] for t in sym_trades["variant_g_cq_rw_ha2"])), 2) if sym_trades["variant_g_cq_rw_ha2"] else 0.0,
        }

        if idx % 25 == 0 or idx == len(symbols):
            elapsed = time.time() - t0
            print(f"Processed {idx}/{len(symbols)} instruments ({total_evaluated_bars} bars, {elapsed:.1f}s)...")

    # Rejected signals analysis: what happened to signals rejected by Variant G vs Baseline?
    # Find signals in Baseline that are NOT in Variant G
    g_trade_keys = {(t["symbol"], t["time"], t["direction"]) for t in trades_by_var["variant_g_cq_rw_ha2"]}
    rejected_trades = [t for t in trades_by_var["baseline"] if (t["symbol"], t["time"], t["direction"]) not in g_trade_keys]
    rejected_summary = summarize_variant(rejected_trades)

    # Cohort analyses:
    # 1. FULL_206_UNIVERSE
    # 2. CORE_31_SUBSET
    # 3. EXPANDED_175_SUBSET
    cohorts = ["ALL_206", "CORE_31", "EXPANDED_175"]
    final_output: Dict[str, Any] = {
        "metadata": {
            "total_instruments": len(symbols),
            "total_bars": total_evaluated_bars,
            "date_generated": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "rejected_signals_analysis": rejected_summary,
        "cohorts": {},
        "per_instrument": per_symbol_summary,
    }

    for cohort in cohorts:
        final_output["cohorts"][cohort] = {}
        for var in variants:
            raw_trades = trades_by_var[var]
            if cohort == "CORE_31":
                filtered_trades = [t for t in raw_trades if t["is_in_31"]]
            elif cohort == "EXPANDED_175":
                filtered_trades = [t for t in raw_trades if not t["is_in_31"]]
            else:
                filtered_trades = raw_trades

            long_trades = [t for t in filtered_trades if t["direction"] == "LONG"]
            short_trades = [t for t in filtered_trades if t["direction"] == "SHORT"]

            final_output["cohorts"][cohort][var] = {
                "OVERALL": summarize_variant(filtered_trades),
                "LONG": summarize_variant(long_trades),
                "SHORT": summarize_variant(short_trades),
            }

    # Save to backtesting/9_26_ema_cross/results_9_26_ha_variants_206.json
    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_9_26_ha_variants_206.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(final_output, f, indent=2)

    print("\n" + "=" * 90)
    print("FULL 206-INSTRUMENT HISTORICAL BACKTEST COMPLETE")
    print("=" * 90)
    print(f"Total Bars Evaluated   : {total_evaluated_bars:,}")
    print(f"Results Saved To       : {out_file}")
    
    # Print high-level overview
    print("\n" + "-" * 90)
    print("PORTFOLIO COMPARISON SUMMARY (ALL 206 INSTRUMENTS)")
    print("-" * 90)
    print(f"{'Variant':<22} | {'Count':<7} | {'Win Rate':<10} | {'PF':<6} | {'Max DD':<10} | {'Net PnL':<12}")
    print("-" * 90)
    for var in variants:
        st = final_output["cohorts"]["ALL_206"][var]["OVERALL"]
        print(f"{var:<22} | {st['count']:<7} | {st['win_rate']:<10.2f}% | {st['profit_factor']:<6.2f} | -{st['max_drawdown']:<9.2f}% | {st['net_pnl']:<+12.2f}%")
    print("-" * 90)


if __name__ == "__main__":
    run_206_simulation()
