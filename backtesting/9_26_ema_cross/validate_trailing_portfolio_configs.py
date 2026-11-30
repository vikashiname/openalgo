#!/usr/bin/env python3
"""
validate_trailing_portfolio_configs.py

Phase 4: Full Quantitative Validation of 5 Exit Configurations under Chronological Portfolio Constraints:
- Config A: Fixed +2.0% Target / -6.0% Stop / 12H Time Exit
- Config B: ₹10,000 Activation / ₹5,000 Giveback
- Config C: ₹10,000 Activation / ₹3,000 Giveback
- Config D: ₹15,000 Activation / ₹5,000 Giveback
- Config E: ₹20,000 Activation / ₹5,000 Giveback

Simulates Variant F (Champion) under:
1. Individual Trade Level (Unconstrained)
2. Chronological Portfolio Level (₹50L Capital, Max 10 Concurrent Positions, 20% Margin, 0.07% Friction)
Under the defensible Strict Intrabar Sequence Model (O -> L -> H -> C for Bull, O -> H -> L -> C for Bear).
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
    CATASTROPHE_SL_PCT,
)
from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    calculate_indicators,
    compute_heikin_ashi,
    evaluate_heikin_ashi_filter,
)

INITIAL_CAPITAL_RS = 5000000.0
MAX_CONCURRENT_POSITIONS = 10
MARGIN_REQ_PCT = 0.20

CONFIGS = {
    "Config_A_fixed_2pct": {"name": "Fixed +2.0% Target", "use_tp": True, "tp_pct": 2.0, "use_trail": False, "act_rs": 0, "gb_rs": 0, "fl_rs": 0},
    "Config_B_trail_10k_5k": {"name": "Trail ₹10k/₹5k", "use_tp": False, "tp_pct": 0.0, "use_trail": True, "act_rs": 10000.0, "gb_rs": 5000.0, "fl_rs": 5000.0},
    "Config_C_trail_10k_3k": {"name": "Trail ₹10k/₹3k", "use_tp": False, "tp_pct": 0.0, "use_trail": True, "act_rs": 10000.0, "gb_rs": 3000.0, "fl_rs": 7000.0},
    "Config_D_trail_15k_5k": {"name": "Trail ₹15k/₹5k", "use_tp": False, "tp_pct": 0.0, "use_trail": True, "act_rs": 15000.0, "gb_rs": 5000.0, "fl_rs": 10000.0},
    "Config_E_trail_20k_5k": {"name": "Trail ₹20k/₹5k", "use_tp": False, "tp_pct": 0.0, "use_trail": True, "act_rs": 20000.0, "gb_rs": 5000.0, "fl_rs": 15000.0},
}


def run_exit_validation():
    print("Loading data for trailing exit configurations portfolio validation...")
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    data_map = load_all_data()

    symbols = sorted(list(data_map.keys()))

    events = []
    print("Extracting Variant F candidate signals...")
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
            c_time = df.index[i]
            c_close = float(c_bar["close"])
            c_open = float(c_bar["open"])
            c_high = float(c_bar["high"])
            c_low = float(c_bar["low"])
            c_atr = float(c_bar.get("atr14", 0.0))

            is_bull_ema = (float(p_bar["ema9"]) <= float(p_bar["ema26"])) and (float(c_bar["ema9"]) > float(c_bar["ema26"]))
            if is_bull_ema: pending_bull_ema = {"idx": i, "time": c_time, "price": c_close}

            is_bear_ema = (float(p_bar["ema9"]) >= float(p_bar["ema26"])) and (float(c_bar["ema9"]) < float(c_bar["ema26"]))
            if is_bear_ema: pending_bear_ema = {"idx": i, "time": c_time, "price": c_close}

            is_bull_macd = (float(p_bar["macd"]) <= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) > float(c_bar["macd_signal"]))
            if is_bull_macd: pending_bull_macd = {"idx": i, "time": c_time, "price": c_close}

            is_bear_macd = (float(p_bar["macd"]) >= float(p_bar["macd_signal"])) and (float(c_bar["macd"]) < float(c_bar["macd_signal"]))
            if is_bear_macd: pending_bear_macd = {"idx": i, "time": c_time, "price": c_close}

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
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                if cq and ha2:
                    events.append({
                        "symbol": sym, "time": c_time, "direction": "LONG",
                        "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                        "rvol": prior_rvol, "df": df,
                    })

            if confirmed_short and rvol_pass and ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close < c_open) and min_rng and (clv <= 0.60)
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                if cq and ha2:
                    events.append({
                        "symbol": sym, "time": c_time, "direction": "SHORT",
                        "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                        "rvol": prior_rvol, "df": df,
                    })

    events.sort(key=lambda x: x["time"])
    all_times = sorted(list({e["time"] for e in events}))
    print(f"Total Variant F signals: {len(events)}")

    # --------------------------------------------------------------------------
    # Simulation Engine for a specific configuration
    # --------------------------------------------------------------------------
    def simulate_config_portfolio(cfg_key: str) -> Dict[str, Any]:
        cfg = CONFIGS[cfg_key]
        use_tp = cfg["use_tp"]
        tp_pct = cfg["tp_pct"]
        use_trail = cfg["use_trail"]
        act_rs = cfg["act_rs"]
        gb_rs = cfg["gb_rs"]
        fl_rs = cfg["fl_rs"]

        cash = INITIAL_CAPITAL_RS
        peak_equity = INITIAL_CAPITAL_RS
        max_dd_rs = 0.0
        active_positions: List[Dict[str, Any]] = []
        closed_trades: List[Dict[str, Any]] = []
        skipped_capacity = 0
        skipped_margin = 0

        events_by_time: Dict[pd.Timestamp, List[Dict[str, Any]]] = {}
        for e in events:
            events_by_time.setdefault(e["time"], []).append(e)

        for curr_time in all_times:
            # 1. Update/Close existing active positions
            remaining_positions = []
            for pos in active_positions:
                df_sym = pos["df"]
                cur_bar_idx = pos["curr_bar_idx"] + 1
                pos["curr_bar_idx"] = cur_bar_idx
                pos["bars_held"] += 1

                entry_px = pos["entry_px"]
                lot = pos["lot"]
                direction = pos["dir"]
                friction = entry_px * lot * (FRICTION_PCT / 100.0)

                if cur_bar_idx >= len(df_sym):
                    exit_px = float(df_sym.iloc[-1]["close"])
                    pnl_gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"sym": pos["sym"], "dir": direction, "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "DATA_END", "exit_px": exit_px})
                    continue

                bar = df_sym.iloc[cur_bar_idx]
                o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

                if direction == "LONG":
                    peak_gross = (h - entry_px) * lot
                    trough_gross = (l - entry_px) * lot
                    close_gross = (c - entry_px) * lot
                    sl_px = entry_px * (1.0 - CATASTROPHE_SL_PCT / 100.0)
                    tp_px = entry_px * (1.0 + tp_pct / 100.0)
                    hit_sl = (l <= sl_px)
                    hit_tp = (h >= tp_px) if use_tp else False
                    is_bull = (c >= o)
                else:
                    peak_gross = (entry_px - l) * lot
                    trough_gross = (entry_px - h) * lot
                    close_gross = (entry_px - c) * lot
                    sl_px = entry_px * (1.0 + CATASTROPHE_SL_PCT / 100.0)
                    tp_px = entry_px * (1.0 - tp_pct / 100.0)
                    hit_sl = (h >= sl_px)
                    hit_tp = (l <= tp_px) if use_tp else False
                    is_bull = (c <= o)  # In direction of trade

                peak_net = peak_gross - friction
                trough_net = trough_gross - friction
                close_net = close_gross - friction

                # 1. Check Catastrophe Stop Loss
                if hit_sl:
                    exit_px = min(o, sl_px) if direction == "LONG" else max(o, sl_px)
                    pnl_gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"sym": pos["sym"], "dir": direction, "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "STOP_LOSS", "exit_px": exit_px})
                    continue

                # 2. Check Trailing Profit Lock (Strict Intrabar Sequence)
                trail_hit = False
                if use_trail:
                    if pos["trail_active"]:
                        if peak_net > pos["highest_profit"]:
                            pos["highest_profit"] = peak_net
                            new_trail = pos["highest_profit"] - gb_rs
                            if new_trail > pos["trail_stop"]:
                                pos["trail_stop"] = new_trail

                        if trough_net <= pos["trail_stop"]:
                            trail_hit = True
                            needed_gross = pos["trail_stop"] + friction
                            req_px = entry_px + (needed_gross / lot) if direction == "LONG" else entry_px - (needed_gross / lot)
                            exit_px = min(o, req_px) if direction == "LONG" else max(o, req_px)
                    else:
                        if peak_net >= act_rs:
                            pos["trail_active"] = True
                            pos["highest_profit"] = peak_net
                            pos["trail_stop"] = max(fl_rs, peak_net - gb_rs)

                            # Directional intrabar sequence check
                            check_breach = (close_net <= pos["trail_stop"]) if is_bull else (trough_net <= pos["trail_stop"])
                            if check_breach:
                                trail_hit = True
                                needed_gross = pos["trail_stop"] + friction
                                req_px = entry_px + (needed_gross / lot) if direction == "LONG" else entry_px - (needed_gross / lot)
                                exit_px = min(o, req_px) if direction == "LONG" else max(o, req_px)

                    if trail_hit:
                        pnl_gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                        net_pnl = pnl_gross - friction
                        cash += (pos["margin"] + net_pnl)
                        closed_trades.append({"sym": pos["sym"], "dir": direction, "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TRAILING_STOP", "exit_px": exit_px})
                        continue

                # 3. Check Fixed Target Hit
                if hit_tp:
                    exit_px = max(o, tp_px) if direction == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"sym": pos["sym"], "dir": direction, "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TARGET_HIT", "exit_px": exit_px})
                    continue

                # 4. Check 12H Time Exit
                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"sym": pos["sym"], "dir": direction, "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TIME_EXIT", "exit_px": exit_px})
                    continue

                remaining_positions.append(pos)

            active_positions = remaining_positions

            # 2. Open new candidate positions
            new_cands = events_by_time.get(curr_time, [])
            if new_cands:
                new_cands.sort(key=lambda x: x["rvol"], reverse=True)
                for cand in new_cands:
                    if len(active_positions) >= MAX_CONCURRENT_POSITIONS:
                        skipped_capacity += 1
                        continue

                    contract_val = cand["entry_px"] * cand["lot_size"]
                    req_margin = contract_val * MARGIN_REQ_PCT
                    if cash < req_margin:
                        skipped_margin += 1
                        continue

                    cash -= req_margin
                    active_positions.append({
                        "sym": cand["symbol"],
                        "dir": cand["direction"],
                        "entry_px": cand["entry_px"],
                        "lot": cand["lot_size"],
                        "margin": req_margin,
                        "df": cand["df"],
                        "curr_bar_idx": cand["entry_idx"],
                        "bars_held": 0,
                        "trail_active": False,
                        "highest_profit": -np.inf,
                        "trail_stop": -np.inf,
                    })

            # Calculate total current equity
            active_margin = sum(p["margin"] for p in active_positions)
            active_unrealized = 0.0
            for p in active_positions:
                cur_close = float(p["df"].iloc[p["curr_bar_idx"]]["close"])
                unreal_gross = (cur_close - p["entry_px"]) * p["lot"] if p["dir"] == "LONG" else (p["entry_px"] - cur_close) * p["lot"]
                active_unrealized += (unreal_gross - p["entry_px"] * p["lot"] * (FRICTION_PCT / 100.0))

            current_equity = cash + active_margin + active_unrealized
            if current_equity > peak_equity:
                peak_equity = current_equity
            dd_rs = peak_equity - current_equity
            if dd_rs > max_dd_rs:
                max_dd_rs = dd_rs

        # Close remaining
        for pos in active_positions:
            exit_px = float(pos["df"].iloc[pos["curr_bar_idx"]]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            net_pnl = pnl_gross - pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
            cash += (pos["margin"] + net_pnl)
            closed_trades.append({"sym": pos["sym"], "dir": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "SIM_END", "exit_px": exit_px})

        final_equity = cash
        net_profit_rs = final_equity - INITIAL_CAPITAL_RS
        total_pnl_pct = (net_profit_rs / INITIAL_CAPITAL_RS) * 100.0
        max_dd_pct = (max_dd_rs / peak_equity * 100.0) if peak_equity > 0 else 0.0

        n_trades = len(closed_trades)
        wins = [t for t in closed_trades if t["net_pnl"] > 0]
        losses = [t for t in closed_trades if t["net_pnl"] <= 0]
        win_rate = (len(wins) / n_trades * 100.0) if n_trades > 0 else 0.0

        gross_win = sum(t["net_pnl"] for t in wins)
        gross_loss = abs(sum(t["net_pnl"] for t in losses))
        pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

        # Directional breakdown
        longs = [t for t in closed_trades if t["dir"] == "LONG"]
        shorts = [t for t in closed_trades if t["dir"] == "SHORT"]

        long_net = sum(t["net_pnl"] for t in longs)
        short_net = sum(t["net_pnl"] for t in shorts)

        # Reason counts
        tp_hits = sum(1 for t in closed_trades if t["reason"] == "TARGET_HIT")
        trail_hits = sum(1 for t in closed_trades if t["reason"] == "TRAILING_STOP")
        sl_hits = sum(1 for t in closed_trades if t["reason"] == "STOP_LOSS")
        time_exits = sum(1 for t in closed_trades if "TIME_EXIT" in t["reason"])

        avg_bars = np.mean([t["bars_held"] for t in closed_trades]) if closed_trades else 0.0

        return {
            "config": cfg["name"],
            "total_trades": n_trades,
            "win_rate": round(win_rate, 2),
            "profit_factor": round(pf, 2),
            "return_pct": round(total_pnl_pct, 2),
            "net_profit_rs": round(net_profit_rs, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "max_drawdown_rs": round(max_dd_rs, 2),
            "long_trades": len(longs),
            "long_net_rs": round(long_net, 2),
            "short_trades": len(shorts),
            "short_net_rs": round(short_net, 2),
            "target_hits": tp_hits,
            "trailing_hits": trail_hits,
            "sl_hits": sl_hits,
            "time_exits": time_exits,
            "avg_bars_held": round(avg_bars, 1),
            "skipped_capacity": skipped_capacity,
        }

    print("\n" + "=" * 130)
    print("CHRONOLOGICAL PORTFOLIO COMPARISON OF 5 EXIT CONFIGURATIONS (VARIANT F, ₹50L CAPITAL, MAX 10 POSITIONS)")
    print("=" * 130)
    print(f"{'Exit Configuration':<24} | {'Trades':<7} | {'Win%':<6} | {'PF':<5} | {'Net Return':<11} | {'Net Profit ₹':<13} | {'Max DD':<9} | {'Long ₹':<11} | {'Short ₹':<11} | {'TP':<5} | {'Trail':<6} | {'SL':<4} | {'Time':<5}")
    print("-" * 130)

    portfolio_exit_results = {}
    for c_key in CONFIGS.keys():
        res = simulate_config_portfolio(c_key)
        portfolio_exit_results[c_key] = res
        print(f"{res['config']:<24} | {res['total_trades']:<7} | {res['win_rate']:>5.1f}% | {res['profit_factor']:>5.2f} | {res['return_pct']:>+9.2f}% | ₹{res['net_profit_rs']:>11,.0f} | -{res['max_drawdown_pct']:>6.2f}% | ₹{res['long_net_rs']:>9,.0f} | ₹{res['short_net_rs']:>9,.0f} | {res['target_hits']:>5} | {res['trailing_hits']:>6} | {res['sl_hits']:>4} | {res['time_exits']:>5}")

    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_trailing_configs_portfolio.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(portfolio_exit_results, f, indent=2)
    print(f"\nExported trailing configurations portfolio results to: {out_file}")


if __name__ == "__main__":
    run_exit_validation()
