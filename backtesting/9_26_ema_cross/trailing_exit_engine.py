"""
================================================================================
NFO 9/26 EMA CROSS: COMPREHENSIVE EIGHT-VARIANT & ₹10,000 PROFIT-LOCK ENGINE
================================================================================
Evaluates all 206 NFO Stock Futures across 1,015,171 completed 1H bars (2023-2026).
Compares all 8 Strategy Variants:
  A. Baseline (Original EMA 9/26 + MACD + RVOL >= 0.80 + Daily EMA 50)
  B. Variant A: CQ (Candle Quality: CLV, Range >= 0.25 ATR)
  C. Variant B: HA-1 (1-Candle Heikin-Ashi Confirmation)
  D. Variant C: HA-2 (2-Candle Heikin-Ashi Confirmation)
  E. Variant D: CQ + HA-1
  F. Variant E: CQ + HA-2
  G. Variant F: CQ + RW + HA-1 (Rejection Wick <= 50%)
  H. Variant G: CQ + RW + HA-2 (Rejection Wick <= 50%)

Simulates 4 Distinct Exit Configurations:
  1. Exit Model 1: Benchmark Fixed (+2.00% Target, -6.00% SL, 12H Time Exit)
  2. Exit Model 2: Trailing Profit-Lock (₹10,000 Activation, ₹5,000 Giveback, -6% SL, 12H Time Exit)
  3. Exit Model 3: Hybrid (+2.00% Target OR ₹10k/₹5k Trailing Exit, -6% SL, 12H Time Exit)
  4. Exit Model 4: Extended Swing Trailing (₹10,000 Activation, ₹5,000 Giveback, -6% SL, 30H Time Exit)

Evaluates Across:
  - ALL_206 Universe
  - CORE_31 Subset
  - EXPANDED_175 Subset
  - COMMON_WINDOW (2024-11-27 to 2026-09-09)
  - LONG vs SHORT vs OVERALL
  - Trade-level statistics (Rupees and Percentage)
  - Chronological Portfolio Simulation (Max 10 Concurrent Positions, ₹50L Capital)
================================================================================
"""

import sys
import json
import time
from pathlib import Path
from typing import Dict, List, Tuple, Any, Optional

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backtesting/9_26_ema_cross"))
sys.path.insert(0, str(REPO_ROOT))

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    NFO_UNIVERSE,
    calculate_indicators,
    compute_heikin_ashi,
    evaluate_heikin_ashi_filter,
)

import importlib
scanner_mod = importlib.import_module("9_26_ema_cross")
DEFAULT_31_UNIVERSE = set(scanner_mod.DEFAULT_31_UNIVERSE)

DATA_DIR = REPO_ROOT / "backtesting/9_26_ema_cross/data"
LOT_SIZE_FILE = REPO_ROOT / "backtesting/reports/nfo_master_universe_2020_2026.csv"

# Cost & Risk Parameters
FRICTION_PCT = 0.07       # 0.07% round-trip friction on notional turnover
SWING_TP_PCT = 2.00       # +2.00% benchmark target
CATASTROPHE_SL_PCT = 6.00 # -6.00% catastrophe stop loss

# Trailing Profit-Lock Parameters (Rupees)
TRAIL_ACTIVATE_RS = 10000.0  # ₹10,000 activation threshold
TRAIL_GIVEBACK_RS = 5000.0   # ₹5,000 maximum trailing giveback
TRAIL_FLOOR_RS = 5000.0      # Minimum protected profit once activated

# Common Date Window boundaries
COMMON_START = pd.Timestamp("2024-11-27", tz="Asia/Kolkata")
COMMON_END = pd.Timestamp("2026-09-09 23:59:59", tz="Asia/Kolkata")


def load_lot_sizes() -> Dict[str, int]:
    """Loads current lot sizes for all NFO instruments."""
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    # Defaults fallback if any symbol missing
    for s in NFO_UNIVERSE:
        if s not in lot_map:
            lot_map[s] = 500
    return lot_map


def load_all_data() -> Dict[str, pd.DataFrame]:
    """Loads cleaned 1H OHLCV parquet data for all available instruments."""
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
    print(f"Loaded {len(data_map)} instruments successfully.")
    return data_map


def simulate_trade_exits(
    df: pd.DataFrame,
    entry_idx: int,
    direction: str,
    lot_size: int,
    max_horizon_bars: int = 30
) -> Dict[str, Dict[str, Any]]:
    """
    Simulates all 4 exit configurations on the actual completed OHLC bars
    starting strictly at entry_idx + 1 (strictly lookahead-free).
    
    Uses standard OHLC prices (never synthetic HA prices).
    Includes conservative execution assumption: if both favorable and adverse levels
    are crossed in the same bar, the adverse level triggers first.
    """
    n = len(df)
    entry_bar = df.iloc[entry_idx]
    entry_px = float(entry_bar["close"])
    entry_time = str(df.index[entry_idx])
    
    forward_slice = df.iloc[entry_idx + 1 : min(entry_idx + max_horizon_bars + 1, n)]
    slice_len = len(forward_slice)
    
    contract_val = entry_px * lot_size
    friction_rs = contract_val * (FRICTION_PCT / 100.0)
    
    # 1. Forward price returns helper
    f1 = float(df.iloc[entry_idx + 1]["close"]) if entry_idx + 1 < n else entry_px
    f3 = float(df.iloc[entry_idx + 3]["close"]) if entry_idx + 3 < n else entry_px
    f6 = float(df.iloc[entry_idx + 6]["close"]) if entry_idx + 6 < n else entry_px
    f12 = float(df.iloc[min(entry_idx + 12, n - 1)]["close"])
    
    if direction == "LONG":
        ret_1h = ((f1 - entry_px) / entry_px) * 100.0
        ret_3h = ((f3 - entry_px) / entry_px) * 100.0
        ret_6h = ((f6 - entry_px) / entry_px) * 100.0
        ret_12h = ((f12 - entry_px) / entry_px) * 100.0
    else:
        ret_1h = ((entry_px - f1) / entry_px) * 100.0
        ret_3h = ((entry_px - f3) / entry_px) * 100.0
        ret_6h = ((entry_px - f6) / entry_px) * 100.0
        ret_12h = ((entry_px - f12) / entry_px) * 100.0

    # Overall MFE and MAE across forward window
    if not forward_slice.empty:
        max_hi = float(forward_slice["high"].max())
        min_lo = float(forward_slice["low"].min())
        if direction == "LONG":
            mfe_pct = ((max_hi - entry_px) / entry_px) * 100.0
            mae_pct = ((min_lo - entry_px) / entry_px) * 100.0
        else:
            mfe_pct = ((entry_px - min_lo) / entry_px) * 100.0
            mae_pct = ((entry_px - max_hi) / entry_px) * 100.0
    else:
        mfe_pct = 0.0
        mae_pct = 0.0

    follow_through = (mfe_pct >= 1.0) and (ret_6h > 0)
    false_breakout = (mae_pct <= -1.5) and (mfe_pct < 0.75)
    dir_success = (ret_6h > 0)

    # --------------------------------------------------------------------------
    # Simulation Runner for a specified configuration
    # --------------------------------------------------------------------------
    def run_sim(use_tp: bool, use_trail: bool, horizon_bars: int) -> Dict[str, Any]:
        highest_net_profit_rs = -np.inf
        trailing_stop_profit_rs = -np.inf
        trail_activated = False
        
        exit_reason = f"TIME_EXIT_{horizon_bars}H"
        exit_px = float(forward_slice.iloc[min(horizon_bars - 1, slice_len - 1)]["close"]) if slice_len > 0 else entry_px
        exit_bar_idx = min(horizon_bars - 1, slice_len - 1) if slice_len > 0 else 0
        bars_held = exit_bar_idx + 1

        for step in range(min(horizon_bars, slice_len)):
            bar = forward_slice.iloc[step]
            o = float(bar["open"])
            h = float(bar["high"])
            l = float(bar["low"])
            c = float(bar["close"])

            # Intrabar price points
            if direction == "LONG":
                peak_gross_rs = (h - entry_px) * lot_size
                trough_gross_rs = (l - entry_px) * lot_size
                close_gross_rs = (c - entry_px) * lot_size
                catastrophe_price = entry_px * (1.0 - CATASTROPHE_SL_PCT / 100.0)
                tp_price = entry_px * (1.0 + SWING_TP_PCT / 100.0)
                hit_sl = (l <= catastrophe_price)
                hit_tp = (h >= tp_price) if use_tp else False
            else:
                peak_gross_rs = (entry_px - l) * lot_size
                trough_gross_rs = (entry_px - h) * lot_size
                close_gross_rs = (entry_px - c) * lot_size
                catastrophe_price = entry_px * (1.0 + CATASTROPHE_SL_PCT / 100.0)
                tp_price = entry_px * (1.0 - SWING_TP_PCT / 100.0)
                hit_sl = (h >= catastrophe_price)
                hit_tp = (l <= tp_price) if use_tp else False

            peak_net_rs = peak_gross_rs - friction_rs
            trough_net_rs = trough_gross_rs - friction_rs
            close_net_rs = close_gross_rs - friction_rs

            # Check Catastrophe SL first (Conservative assumption: SL hits before TP/Trailing)
            if hit_sl:
                exit_reason = "STOP_LOSS"
                # If bar opened beyond SL, exit at open (gap risk)
                if direction == "LONG":
                    exit_px = min(o, catastrophe_price)
                else:
                    exit_px = max(o, catastrophe_price)
                exit_bar_idx = step
                bars_held = step + 1
                break

            # Update trailing profit lock if enabled
            if use_trail:
                # Update peak profit seen
                if peak_net_rs > highest_net_profit_rs:
                    highest_net_profit_rs = peak_net_rs

                # Activation check
                if not trail_activated and highest_net_profit_rs >= TRAIL_ACTIVATE_RS:
                    trail_activated = True
                    trailing_stop_profit_rs = max(TRAIL_FLOOR_RS, highest_net_profit_rs - TRAIL_GIVEBACK_RS)
                elif trail_activated:
                    new_trail = highest_net_profit_rs - TRAIL_GIVEBACK_RS
                    if new_trail > trailing_stop_profit_rs:
                        trailing_stop_profit_rs = new_trail

                # Check if trailing stop profit was breached intrabar
                if trail_activated and trough_net_rs <= trailing_stop_profit_rs:
                    exit_reason = "TRAILING_STOP_HIT"
                    # Required price to achieve trailing_stop_profit_rs
                    needed_gross_rs = trailing_stop_profit_rs + friction_rs
                    if direction == "LONG":
                        req_px = entry_px + (needed_gross_rs / lot_size)
                        exit_px = min(o, req_px) if o < req_px else req_px
                    else:
                        req_px = entry_px - (needed_gross_rs / lot_size)
                        exit_px = max(o, req_px) if o > req_px else req_px
                    exit_bar_idx = step
                    bars_held = step + 1
                    break

            # Check fixed TP if enabled
            if hit_tp:
                exit_reason = "TARGET_HIT"
                if direction == "LONG":
                    exit_px = max(o, tp_price) if o > tp_price else tp_price
                else:
                    exit_px = min(o, tp_price) if o < tp_price else tp_price
                exit_bar_idx = step
                bars_held = step + 1
                break

        # Calculate final trade outcomes
        if direction == "LONG":
            trade_gross_rs = (exit_px - entry_px) * lot_size
            ret_pct = ((exit_px - entry_px) / entry_px) * 100.0
        else:
            trade_gross_rs = (entry_px - exit_px) * lot_size
            ret_pct = ((entry_px - exit_px) / entry_px) * 100.0

        trade_net_rs = trade_gross_rs - friction_rs
        net_ret_pct = ret_pct - FRICTION_PCT

        return {
            "entry_time": entry_time,
            "entry_px": entry_px,
            "exit_px": exit_px,
            "exit_reason": exit_reason,
            "bars_held": bars_held,
            "gross_pnl_rs": round(trade_gross_rs, 2),
            "net_pnl_rs": round(trade_net_rs, 2),
            "raw_pnl_pct": round(ret_pct, 4),
            "net_pnl_pct": round(net_ret_pct, 4),
            "is_win": trade_net_rs > 0,
            "ret_1h": ret_1h, "ret_3h": ret_3h, "ret_6h": ret_6h, "ret_12h": ret_12h,
            "mfe_pct": mfe_pct, "mae_pct": mae_pct,
            "dir_success": dir_success,
            "follow_through": follow_through,
            "false_breakout": false_breakout,
            "lot_size": lot_size,
        }

    return {
        "model_1_fixed_tp": run_sim(use_tp=True, use_trail=False, horizon_bars=12),
        "model_2_trailing_lock": run_sim(use_tp=False, use_trail=True, horizon_bars=12),
        "model_3_hybrid": run_sim(use_tp=True, use_trail=True, horizon_bars=12),
        "model_4_swing_trailing": run_sim(use_tp=False, use_trail=True, horizon_bars=30),
    }


def compute_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Computes comprehensive quantitative performance statistics in rupees and percent."""
    if not trades:
        return {
            "count": 0, "win_rate": 0.0, "dir_success_rate": 0.0,
            "follow_through_rate": 0.0, "false_breakout_rate": 0.0,
            "avg_mfe": 0.0, "avg_mae": 0.0,
            "ret_1h": 0.0, "ret_3h": 0.0, "ret_6h": 0.0, "ret_12h": 0.0,
            "total_net_pnl_rs": 0.0, "avg_trade_pnl_rs": 0.0,
            "net_pnl_pct": 0.0, "max_drawdown_rs": 0.0, "max_drawdown_pct": 0.0,
            "profit_factor": 0.0, "avg_bars_held": 0.0,
            "tp_hit_count": 0, "trail_hit_count": 0, "sl_hit_count": 0, "time_exit_count": 0,
        }

    df = pd.DataFrame(trades)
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
    avg_bars = float(df["bars_held"].mean())

    total_net_rs = float(df["net_pnl_rs"].sum())
    avg_trade_rs = total_net_rs / count
    net_pnl_pct = float(df["net_pnl_pct"].sum())

    gross_win_rs = float(wins["net_pnl_rs"].sum()) if not wins.empty else 0.0
    gross_loss_rs = abs(float(losses["net_pnl_rs"].sum())) if not losses.empty else 0.0
    pf = (gross_win_rs / gross_loss_rs) if gross_loss_rs > 0 else (99.0 if gross_win_rs > 0 else 0.0)

    # Chronological Max Drawdown
    sorted_trades = sorted(trades, key=lambda x: str(x.get("entry_time", "")))
    pnl_rs_series = [t["net_pnl_rs"] for t in sorted_trades]
    pnl_pct_series = [t["net_pnl_pct"] for t in sorted_trades]
    
    eq_rs = np.cumsum(pnl_rs_series)
    peak_rs = -np.inf
    max_dd_rs = 0.0
    for e in eq_rs:
        if e > peak_rs: peak_rs = e
        dd = peak_rs - e
        if dd > max_dd_rs: max_dd_rs = dd

    eq_pct = np.cumsum(pnl_pct_series)
    peak_pct = -np.inf
    max_dd_pct = 0.0
    for e in eq_pct:
        if e > peak_pct: peak_pct = e
        dd = peak_pct - e
        if dd > max_dd_pct: max_dd_pct = dd

    # Exit reason counts
    tp_hits = int((df["exit_reason"] == "TARGET_HIT").sum())
    trail_hits = int((df["exit_reason"] == "TRAILING_STOP_HIT").sum())
    sl_hits = int((df["exit_reason"] == "STOP_LOSS").sum())
    time_exits = int((df["exit_reason"].str.startswith("TIME_EXIT")).sum())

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
        "avg_bars_held": round(avg_bars, 1),
        "total_net_pnl_rs": round(total_net_rs, 2),
        "avg_trade_pnl_rs": round(avg_trade_rs, 2),
        "net_pnl_pct": round(net_pnl_pct, 2),
        "max_drawdown_rs": round(max_dd_rs, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "profit_factor": round(pf, 2),
        "tp_hit_count": tp_hits,
        "trail_hit_count": trail_hits,
        "sl_hit_count": sl_hits,
        "time_exit_count": time_exits,
    }


def run_full_validation_and_trailing_research():
    lot_map = load_lot_sizes()
    data_map = load_all_data()
    symbols = sorted(list(data_map.keys()))

    variants = [
        "A_baseline",
        "B_variant_a_cq",
        "C_variant_b_ha1",
        "D_variant_c_ha2",
        "E_variant_d_cq_ha1",
        "F_variant_e_cq_ha2",
        "G_variant_f_cq_rw_ha1",
        "H_variant_g_cq_rw_ha2",
    ]

    models = [
        "model_1_fixed_tp",
        "model_2_trailing_lock",
        "model_3_hybrid",
        "model_4_swing_trailing",
    ]

    # Data structure: trades[variant][model] -> list of trade dicts
    all_trades: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
        v: {m: [] for m in models} for v in variants
    }

    per_instrument_results: Dict[str, Dict[str, Any]] = {}
    total_bars = 0
    t0 = time.time()

    print(f"Beginning Full Eight-Variant & Exit Management Simulation across {len(symbols)} instruments...")

    for idx, sym in enumerate(symbols, 1):
        raw_df = data_map[sym]
        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        n = len(df)
        total_bars += n
        lot_size = lot_map.get(sym, 500)

        pending_bull_ema = None
        pending_bull_macd = None
        pending_bear_ema = None
        pending_bear_macd = None

        sym_baseline_trades = []
        sym_variant_h_trades = []

        for i in range(26, n - 2):
            c_bar = df.iloc[i]
            p_bar = df.iloc[i - 1]
            c_time = df.index[i]
            c_close = float(c_bar["close"])
            c_open = float(c_bar["open"])
            c_high = float(c_bar["high"])
            c_low = float(c_bar["low"])
            c_atr = float(c_bar.get("atr14", 0.0))

            # EMA & MACD Crosses
            is_bull_ema = (float(p_bar["ema9"]) <= float(p_bar["ema26"])) and (float(c_bar["ema9"]) > float(c_bar["ema26"]))
            if is_bull_ema:
                pending_bull_ema = {"idx": i, "time": c_time, "price": c_close}

            is_bear_ema = (float(p_bar["ema9"]) >= float(p_bar["ema26"])) and (float(c_bar["ema9"]) < float(c_bar["ema26"]))
            if is_bear_ema:
                pending_bear_ema = {"idx": i, "time": c_time, "price": c_close}

            is_bull_macd = (float(p_bar["macd"]) <= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) > float(c_bar["macd_signal"]))
            if is_bull_macd:
                pending_bull_macd = {"idx": i, "time": c_time, "price": c_close}

            is_bear_macd = (float(p_bar["macd"]) >= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) < float(c_bar["macd_signal"]))
            if is_bear_macd:
                pending_bear_macd = {"idx": i, "time": c_time, "price": c_close}

            confirmed_long = False
            if is_bull_ema and pending_bull_macd is not None and 0 <= (i - pending_bull_macd["idx"]) <= 2:
                confirmed_long = True
            if not confirmed_long and is_bull_macd and pending_bull_ema is not None and 0 <= (i - pending_bull_ema["idx"]) <= 2:
                confirmed_long = True

            confirmed_short = False
            if is_bear_ema and pending_bear_macd is not None and 0 <= (i - pending_bear_macd["idx"]) <= 2:
                confirmed_short = True
            if not confirmed_short and is_bear_macd and pending_bear_ema is not None and 0 <= (i - pending_bear_ema["idx"]) <= 2:
                confirmed_short = True

            prior_rvol = float(c_bar.get("rvol_prior", 1.0))
            daily_close = float(c_bar.get("daily_close", c_close))
            daily_ema50 = float(c_bar.get("daily_ema_50", 0.0))
            rvol_pass = (prior_rvol >= 0.80)

            df_ha_slice = df_ha.iloc[: i + 1]

            # LONG Signals
            if confirmed_long:
                pending_bull_ema = None
                pending_bull_macd = None
                regime_long = (daily_close > daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_long:
                    # Evaluate all 4 exit models for this trade
                    exit_sims = simulate_trade_exits(df, entry_idx=i, direction="LONG", lot_size=lot_size)

                    # Filters
                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close > c_open) and min_rng_pass and (clv >= 0.40)
                    upper_wick = c_high - c_close
                    rw_pass = (upper_wick / c_range <= 0.50) if c_range > 0 else False

                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                    var_flags = {
                        "A_baseline": True,
                        "B_variant_a_cq": cq_pass,
                        "C_variant_b_ha1": ha1_pass,
                        "D_variant_c_ha2": ha2_pass,
                        "E_variant_d_cq_ha1": cq_pass and ha1_pass,
                        "F_variant_e_cq_ha2": cq_pass and ha2_pass,
                        "G_variant_f_cq_rw_ha1": cq_pass and rw_pass and ha1_pass,
                        "H_variant_g_cq_rw_ha2": cq_pass and rw_pass and ha2_pass,
                    }

                    for m in models:
                        t_data = dict(exit_sims[m])
                        t_data.update({
                            "symbol": sym, "direction": "LONG", "is_in_31": sym in DEFAULT_31_UNIVERSE,
                            "timestamp": c_time,
                        })
                        for v, passed in var_flags.items():
                            if passed:
                                all_trades[v][m].append(t_data)

                    sym_baseline_trades.append(exit_sims["model_1_fixed_tp"])
                    if var_flags["H_variant_g_cq_rw_ha2"]:
                        sym_variant_h_trades.append(exit_sims["model_2_trailing_lock"])

            # SHORT Signals
            if confirmed_short:
                pending_bear_ema = None
                pending_bear_macd = None
                regime_short = (daily_close < daily_ema50) if daily_ema50 > 0 else True
                if rvol_pass and regime_short:
                    exit_sims = simulate_trade_exits(df, entry_idx=i, direction="SHORT", lot_size=lot_size)

                    c_range = c_high - c_low
                    min_rng_pass = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                    clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                    cq_pass = (c_close < c_open) and min_rng_pass and (clv <= 0.60)
                    lower_wick = c_close - c_low
                    rw_pass = (lower_wick / c_range <= 0.50) if c_range > 0 else False

                    ha1_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-1")
                    ha2_pass, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                    var_flags = {
                        "A_baseline": True,
                        "B_variant_a_cq": cq_pass,
                        "C_variant_b_ha1": ha1_pass,
                        "D_variant_c_ha2": ha2_pass,
                        "E_variant_d_cq_ha1": cq_pass and ha1_pass,
                        "F_variant_e_cq_ha2": cq_pass and ha2_pass,
                        "G_variant_f_cq_rw_ha1": cq_pass and rw_pass and ha1_pass,
                        "H_variant_g_cq_rw_ha2": cq_pass and rw_pass and ha2_pass,
                    }

                    for m in models:
                        t_data = dict(exit_sims[m])
                        t_data.update({
                            "symbol": sym, "direction": "SHORT", "is_in_31": sym in DEFAULT_31_UNIVERSE,
                            "timestamp": c_time,
                        })
                        for v, passed in var_flags.items():
                            if passed:
                                all_trades[v][m].append(t_data)

                    sym_baseline_trades.append(exit_sims["model_1_fixed_tp"])
                    if var_flags["H_variant_g_cq_rw_ha2"]:
                        sym_variant_h_trades.append(exit_sims["model_2_trailing_lock"])

        per_instrument_results[sym] = {
            "lot_size": lot_size,
            "baseline_count": len(sym_baseline_trades),
            "baseline_net_rs": round(float(sum(t["net_pnl_rs"] for t in sym_baseline_trades)), 2) if sym_baseline_trades else 0.0,
            "trailing_h_count": len(sym_variant_h_trades),
            "trailing_h_net_rs": round(float(sum(t["net_pnl_rs"] for t in sym_variant_h_trades)), 2) if sym_variant_h_trades else 0.0,
        }

        if idx % 50 == 0 or idx == len(symbols):
            elapsed = time.time() - t0
            print(f"Processed {idx}/{len(symbols)} instruments ({total_bars:,} bars in {elapsed:.1f}s)...")

    # --------------------------------------------------------------------------
    # Aggregation across Cohorts & Exit Models
    # --------------------------------------------------------------------------
    cohorts = ["ALL_206", "CORE_31", "EXPANDED_175", "COMMON_WINDOW"]
    structured_results: Dict[str, Any] = {
        "metadata": {
            "total_instruments": len(symbols),
            "total_bars": total_bars,
            "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "cohorts": {c: {} for c in cohorts},
        "per_instrument": per_instrument_results,
    }

    for c in cohorts:
        for v in variants:
            structured_results["cohorts"][c][v] = {}
            for m in models:
                raw_list = all_trades[v][m]
                if c == "CORE_31":
                    c_trades = [t for t in raw_list if t["is_in_31"]]
                elif c == "EXPANDED_175":
                    c_trades = [t for t in raw_list if not t["is_in_31"]]
                elif c == "COMMON_WINDOW":
                    c_trades = [t for t in raw_list if COMMON_START <= pd.to_datetime(t["timestamp"]) <= COMMON_END]
                else:
                    c_trades = raw_list

                long_trades = [t for t in c_trades if t["direction"] == "LONG"]
                short_trades = [t for t in c_trades if t["direction"] == "SHORT"]

                structured_results["cohorts"][c][v][m] = {
                    "OVERALL": compute_metrics(c_trades),
                    "LONG": compute_metrics(long_trades),
                    "SHORT": compute_metrics(short_trades),
                }

    # Save to JSON
    out_json = REPO_ROOT / "backtesting/9_26_ema_cross/results_trailing_exit_206.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(structured_results, f, indent=2)

    print("\n" + "=" * 100)
    print("ALL 8 VARIANTS & 4 EXIT MODELS SIMULATION COMPLETE")
    print("=" * 100)
    print(f"Results saved to: {out_json}")

    # Print Formatted Performance Tables for ALL_206 under Benchmark vs Trailing Profit-Lock
    print("\n" + "-" * 115)
    print("ALL 206 INSTRUMENTS: EXIT MODEL 1 (BENCHMARK +2% FIXED TP) vs EXIT MODEL 2 (₹10K / ₹5K TRAILING EXIT)")
    print("-" * 115)
    print(f"{'Variant':<25} | {'Trades':<6} | {'Model 1 Win%':<12} | {'Model 1 Net ₹':<15} | {'Model 2 Win%':<12} | {'Model 2 Net ₹':<15} | {'Model 2 PF':<10}")
    print("-" * 115)
    for v in variants:
        m1 = structured_results["cohorts"]["ALL_206"][v]["model_1_fixed_tp"]["OVERALL"]
        m2 = structured_results["cohorts"]["ALL_206"][v]["model_2_trailing_lock"]["OVERALL"]
        print(f"{v:<25} | {m1['count']:<6} | {m1['win_rate']:<12.2f} | ₹{m1['total_net_pnl_rs']:<14,.0f} | {m2['win_rate']:<12.2f} | ₹{m2['total_net_pnl_rs']:<14,.0f} | {m2['profit_factor']:<10.2f}")
    print("-" * 115)


if __name__ == "__main__":
    run_full_validation_and_trailing_research()
