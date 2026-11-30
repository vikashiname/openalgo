#!/usr/bin/env python3
"""
test_exit_configurations.py

Comprehensive Comparative Evaluation of Exit Configurations:
Config A: Original Benchmark (+2% Target / -6% Stop / 12H Time Exit)
Config B: ₹10,000 Activation / ₹5,000 Giveback (Documented Proposed Rule)
Config C: ₹10,000 Activation / ₹3,000 Giveback (Tighter Giveback)
Config D: ₹15,000 Activation / ₹5,000 Giveback (Higher Activation)
Config E: ₹20,000 Activation / ₹5,000 Giveback (High Activation)

Evaluated under:
1. Mode 'original': The exact original intrabar logic (activates on H, exits on L in same bar).
2. Mode 'strict_sequence': Respects candle direction (O->L->H->C for bull, O->H->L->C for bear).
3. Mode 'next_bar': Trail activates at candle close, trailing stops enforced starting next bar.
"""

import sys
import json
from pathlib import Path
from typing import Dict, List, Any

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backtesting/9_26_ema_cross"))
sys.path.insert(0, str(REPO_ROOT))

from trailing_exit_engine import (
    load_all_data,
    LOT_SIZE_FILE,
    FRICTION_PCT,
    SWING_TP_PCT,
    CATASTROPHE_SL_PCT,
)
from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    calculate_indicators,
    compute_heikin_ashi,
    evaluate_heikin_ashi_filter,
)

CONFIGS = {
    "Config_A_fixed_2pct": {"use_tp": True, "tp_pct": 2.0, "use_trail": False, "activate_rs": 0, "giveback_rs": 0, "floor_rs": 0},
    "Config_B_trail_10k_5k": {"use_tp": False, "tp_pct": 0.0, "use_trail": True, "activate_rs": 10000.0, "giveback_rs": 5000.0, "floor_rs": 5000.0},
    "Config_C_trail_10k_3k": {"use_tp": False, "tp_pct": 0.0, "use_trail": True, "activate_rs": 10000.0, "giveback_rs": 3000.0, "floor_rs": 7000.0},
    "Config_D_trail_15k_5k": {"use_tp": False, "tp_pct": 0.0, "use_trail": True, "activate_rs": 15000.0, "giveback_rs": 5000.0, "floor_rs": 10000.0},
    "Config_E_trail_20k_5k": {"use_tp": False, "tp_pct": 0.0, "use_trail": True, "activate_rs": 20000.0, "giveback_rs": 5000.0, "floor_rs": 15000.0},
}


def simulate_single_trade(
    forward_slice: pd.DataFrame,
    entry_px: float,
    direction: str,
    lot: int,
    cfg: Dict[str, Any],
    intrabar_mode: str = "original",
    horizon_bars: int = 12
) -> Dict[str, Any]:
    slice_len = len(forward_slice)
    contract_val = entry_px * lot
    friction_rs = contract_val * (FRICTION_PCT / 100.0)

    exit_reason = f"TIME_EXIT_12H"
    exit_px = float(forward_slice.iloc[-1]["close"]) if slice_len > 0 else entry_px
    exit_step = slice_len

    highest_net_profit_rs = -np.inf
    trailing_stop_profit_rs = -np.inf
    trail_activated = False

    use_tp = cfg["use_tp"]
    use_trail = cfg["use_trail"]
    tp_pct = cfg["tp_pct"]
    act_rs = cfg["activate_rs"]
    gb_rs = cfg["giveback_rs"]
    fl_rs = cfg["floor_rs"]

    for step in range(min(horizon_bars, slice_len)):
        bar = forward_slice.iloc[step]
        o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

        if direction == "LONG":
            peak_gross = (h - entry_px) * lot
            trough_gross = (l - entry_px) * lot
            close_gross = (c - entry_px) * lot
            catastrophe_px = entry_px * (1.0 - CATASTROPHE_SL_PCT / 100.0)
            tp_px = entry_px * (1.0 + tp_pct / 100.0)
            hit_sl = (l <= catastrophe_px)
            hit_tp = (h >= tp_px) if use_tp else False
        else:
            peak_gross = (entry_px - l) * lot
            trough_gross = (entry_px - h) * lot
            close_gross = (entry_px - c) * lot
            catastrophe_px = entry_px * (1.0 + CATASTROPHE_SL_PCT / 100.0)
            tp_px = entry_px * (1.0 - tp_pct / 100.0)
            hit_sl = (h >= catastrophe_px)
            hit_tp = (l <= tp_px) if use_tp else False

        peak_net = peak_gross - friction_rs
        trough_net = trough_gross - friction_rs
        close_net = close_gross - friction_rs

        # 1. Catastrophe SL check first
        if hit_sl:
            exit_reason = "STOP_LOSS"
            exit_px = min(o, catastrophe_px) if direction == "LONG" else max(o, catastrophe_px)
            exit_step = step + 1
            break

        # 2. Trailing Profit Lock
        if use_trail:
            if intrabar_mode == "original":
                if peak_net > highest_net_profit_rs:
                    highest_net_profit_rs = peak_net

                if not trail_activated and highest_net_profit_rs >= act_rs:
                    trail_activated = True
                    trailing_stop_profit_rs = max(fl_rs, highest_net_profit_rs - gb_rs)
                elif trail_activated:
                    new_trail = highest_net_profit_rs - gb_rs
                    if new_trail > trailing_stop_profit_rs:
                        trailing_stop_profit_rs = new_trail

                if trail_activated and trough_net <= trailing_stop_profit_rs:
                    exit_reason = "TRAILING_STOP_HIT"
                    needed_gross = trailing_stop_profit_rs + friction_rs
                    if direction == "LONG":
                        req_px = entry_px + (needed_gross / lot)
                        exit_px = min(o, req_px) if o < req_px else req_px
                    else:
                        req_px = entry_px - (needed_gross / lot)
                        exit_px = max(o, req_px) if o > req_px else req_px
                    exit_step = step + 1
                    break

            elif intrabar_mode == "strict_sequence":
                # Check already active trailing stop against entry price / early trough
                is_bull_candle = (c >= o)
                
                # If trail was already active before this candle
                if trail_activated:
                    if peak_net > highest_net_profit_rs:
                        highest_net_profit_rs = peak_net
                        new_trail = highest_net_profit_rs - gb_rs
                        if new_trail > trailing_stop_profit_rs:
                            trailing_stop_profit_rs = new_trail

                    if trough_net <= trailing_stop_profit_rs:
                        exit_reason = "TRAILING_STOP_HIT"
                        needed_gross = trailing_stop_profit_rs + friction_rs
                        req_px = entry_px + (needed_gross / lot) if direction == "LONG" else entry_px - (needed_gross / lot)
                        exit_px = min(o, req_px) if direction == "LONG" else max(o, req_px)
                        exit_step = step + 1
                        break
                else:
                    # Trail NOT yet active before this candle
                    if peak_net >= act_rs:
                        trail_activated = True
                        highest_net_profit_rs = peak_net
                        trailing_stop_profit_rs = max(fl_rs, peak_net - gb_rs)

                        # Did price exit on this candle?
                        # For LONG: if bullish, O -> L -> H -> C. Low occurred BEFORE High.
                        # Only check if Close breached trailing floor.
                        # If bearish, O -> H -> L -> C. Low occurred AFTER High. Check Low.
                        if direction == "LONG":
                            check_breach = (trough_net <= trailing_stop_profit_rs) if not is_bull_candle else (close_net <= trailing_stop_profit_rs)
                        else:
                            check_breach = (trough_net <= trailing_stop_profit_rs) if is_bull_candle else (close_net <= trailing_stop_profit_rs)

                        if check_breach:
                            exit_reason = "TRAILING_STOP_HIT"
                            needed_gross = trailing_stop_profit_rs + friction_rs
                            req_px = entry_px + (needed_gross / lot) if direction == "LONG" else entry_px - (needed_gross / lot)
                            exit_px = min(o, req_px) if direction == "LONG" else max(o, req_px)
                            exit_step = step + 1
                            break

            elif intrabar_mode == "next_bar":
                # Enforce trailing stop only on bars AFTER the activation bar
                if trail_activated:
                    if peak_net > highest_net_profit_rs:
                        highest_net_profit_rs = peak_net
                        new_trail = highest_net_profit_rs - gb_rs
                        if new_trail > trailing_stop_profit_rs:
                            trailing_stop_profit_rs = new_trail

                    if trough_net <= trailing_stop_profit_rs:
                        exit_reason = "TRAILING_STOP_HIT"
                        needed_gross = trailing_stop_profit_rs + friction_rs
                        req_px = entry_px + (needed_gross / lot) if direction == "LONG" else entry_px - (needed_gross / lot)
                        exit_px = min(o, req_px) if direction == "LONG" else max(o, req_px)
                        exit_step = step + 1
                        break
                else:
                    # Check if close activates for next bar
                    if close_net >= act_rs or peak_net >= act_rs:
                        trail_activated = True
                        highest_net_profit_rs = peak_net
                        trailing_stop_profit_rs = max(fl_rs, peak_net - gb_rs)

        # 3. Fixed TP check
        if hit_tp:
            exit_reason = "TARGET_HIT"
            exit_px = max(o, tp_px) if direction == "LONG" else min(o, tp_px)
            exit_step = step + 1
            break

    gross_pnl = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
    net_pnl = gross_pnl - friction_rs

    return {
        "exit_reason": exit_reason,
        "exit_px": exit_px,
        "gross_pnl": gross_pnl,
        "net_pnl": net_pnl,
        "bars_held": exit_step,
        "is_win": net_pnl > 0,
    }


def run_comparative_exit_audit():
    print("Loading data for exit configuration comparative audit...")
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    data_map = load_all_data()

    symbols = sorted(list(data_map.keys()))

    # Gather Variant H trade entries
    trades = []
    for sym in symbols:
        raw_df = data_map[sym]
        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        n = len(df)
        lot = lot_map.get(sym, 500)

        pending_bull_ema = None
        pending_bull_macd = None
        pending_bear_ema = None
        pending_bear_macd = None

        for i in range(26, n - 2):
            c_bar = df.iloc[i]
            p_bar = df.iloc[i - 1]
            c_close = float(c_bar["close"])
            c_open = float(c_bar["open"])
            c_high = float(c_bar["high"])
            c_low = float(c_bar["low"])
            c_atr = float(c_bar.get("atr14", 0.0))

            is_bull_ema = (float(p_bar["ema9"]) <= float(p_bar["ema26"])) and (float(c_bar["ema9"]) > float(c_bar["ema26"]))
            if is_bull_ema: pending_bull_ema = {"idx": i, "price": c_close}

            is_bear_ema = (float(p_bar["ema9"]) >= float(p_bar["ema26"])) and (float(c_bar["ema9"]) < float(c_bar["ema26"]))
            if is_bear_ema: pending_bear_ema = {"idx": i, "price": c_close}

            is_bull_macd = (float(p_bar["macd"]) <= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) > float(c_bar["macd_signal"]))
            if is_bull_macd: pending_bull_macd = {"idx": i, "price": c_close}

            is_bear_macd = (float(p_bar["macd"]) >= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) < float(c_bar["macd_signal"]))
            if is_bear_macd: pending_bear_macd = {"idx": i, "price": c_close}

            confirmed_long = False
            if is_bull_ema and pending_bull_macd and 0 <= (i - pending_bull_macd["idx"]) <= 2: confirmed_long = True
            if not confirmed_long and is_bull_macd and pending_bull_ema and 0 <= (i - pending_bull_ema["idx"]) <= 2: confirmed_long = True

            confirmed_short = False
            if is_bear_ema and pending_bear_macd and 0 <= (i - pending_bear_macd["idx"]) <= 2: confirmed_short = True
            if not confirmed_short and is_bear_macd and pending_bear_ema and 0 <= (i - pending_bear_ema["idx"]) <= 2: confirmed_short = True

            prior_rvol = float(c_bar.get("rvol_prior", 1.0))
            daily_close = float(c_bar.get("daily_close", c_close))
            daily_ema50 = float(c_bar.get("daily_ema_50", 0.0))
            rvol_pass = (prior_rvol >= 0.80)

            if confirmed_long and rvol_pass and ((daily_close > daily_ema50) if daily_ema50 > 0 else True):
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close > c_open) and min_rng and (clv >= 0.40)
                rw = ((c_high - c_close) / c_range <= 0.50) if c_range > 0 else False
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                if cq and rw and ha2:
                    trades.append({
                        "symbol": sym, "direction": "LONG", "entry_idx": i,
                        "entry_px": c_close, "lot": lot,
                        "forward_slice": df.iloc[i + 1 : min(i + 13, n)]
                    })

            if confirmed_short and rvol_pass and ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close < c_open) and min_rng and (clv <= 0.60)
                rw = ((c_close - c_low) / c_range <= 0.50) if c_range > 0 else False
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                if cq and rw and ha2:
                    trades.append({
                        "symbol": sym, "direction": "SHORT", "entry_idx": i,
                        "entry_px": c_close, "lot": lot,
                        "forward_slice": df.iloc[i + 1 : min(i + 13, n)]
                    })

    print(f"Loaded {len(trades)} trades for comparative exit audit.")

    # Evaluate all 5 configs under all 3 intrabar modes
    results_matrix = {}

    for mode in ["original", "strict_sequence", "next_bar"]:
        results_matrix[mode] = {}
        print(f"\nEvaluating Intrabar Mode: {mode.upper()}")
        print(f"{'Config':<25} | {'Trades':<7} | {'Win%':<6} | {'PF':<5} | {'Net PnL ₹':<14} | {'TP':<5} | {'Trail':<6} | {'SL':<4} | {'Time':<5}")
        print("-" * 85)

        for cfg_name, cfg in CONFIGS.items():
            trade_outs = []
            for t in trades:
                out = simulate_single_trade(
                    forward_slice=t["forward_slice"],
                    entry_px=t["entry_px"],
                    direction=t["direction"],
                    lot=t["lot"],
                    cfg=cfg,
                    intrabar_mode=mode,
                )
                trade_outs.append(out)

            n_trd = len(trade_outs)
            n_win = sum(1 for x in trade_outs if x["net_pnl"] > 0)
            win_rate = (n_win / n_trd * 100.0) if n_trd > 0 else 0.0
            tot_net = sum(x["net_pnl"] for x in trade_outs)
            gross_win = sum(x["net_pnl"] for x in trade_outs if x["net_pnl"] > 0)
            gross_loss = abs(sum(x["net_pnl"] for x in trade_outs if x["net_pnl"] < 0))
            pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

            tp_cnt = sum(1 for x in trade_outs if x["exit_reason"] == "TARGET_HIT")
            tr_cnt = sum(1 for x in trade_outs if x["exit_reason"] == "TRAILING_STOP_HIT")
            sl_cnt = sum(1 for x in trade_outs if x["exit_reason"] == "STOP_LOSS")
            tm_cnt = sum(1 for x in trade_outs if "TIME_EXIT" in x["exit_reason"])

            results_matrix[mode][cfg_name] = {
                "trades": n_trd,
                "win_rate": round(win_rate, 2),
                "profit_factor": round(pf, 2),
                "total_net_pnl_rs": round(tot_net, 2),
                "tp_hits": tp_cnt,
                "trail_hits": tr_cnt,
                "sl_hits": sl_cnt,
                "time_exits": tm_cnt,
            }

            print(f"{cfg_name:<25} | {n_trd:>7} | {win_rate:>5.1f}% | {pf:>5.2f} | ₹{tot_net:>12,.2f} | {tp_cnt:>5} | {tr_cnt:>6} | {sl_cnt:>4} | {tm_cnt:>5}")

    # Save reproduction JSON
    out_json = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_exit_model_reproduction.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results_matrix, f, indent=2)
    print(f"\nExported reproduction JSON to: {out_json}")


if __name__ == "__main__":
    run_comparative_exit_audit()
