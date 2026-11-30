"""
================================================================================
CHRONOLOGICAL CONSTRAINED PORTFOLIO SIMULATION (MAX 10 POSITIONS, ₹50L CAPITAL)
================================================================================
Simulates realistic portfolio execution across all 206 NFO stock futures:
  - Initial Capital: ₹50,00,000 (₹50 Lakhs)
  - Max Concurrent Open Positions: 10
  - Sizing: 1 standard futures lot per position
  - Margin per position: 20% of contract notional value
  - Signals prioritized by RVOL (highest conviction first)
  - Evaluates Exit Model 1 (Benchmark +2% Fixed TP) vs Exit Model 2 (₹10k/₹5k Trailing)
================================================================================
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

RESULTS_JSON = REPO_ROOT / "backtesting/9_26_ema_cross/results_trailing_exit_206.json"
LOT_SIZE_FILE = REPO_ROOT / "backtesting/reports/nfo_master_universe_2020_2026.csv"

INITIAL_CAPITAL_RS = 5000000.0  # ₹50 Lakhs
MAX_CONCURRENT_POSITIONS = 10
MARGIN_REQ_PCT = 0.20           # 20% span margin requirement

# Trailing Profit-Lock Parameters (Rupees)
TRAIL_ACTIVATE_RS = 10000.0  # ₹10,000 activation threshold
TRAIL_GIVEBACK_RS = 5000.0   # ₹5,000 maximum trailing giveback
TRAIL_FLOOR_RS = 5000.0      # Minimum protected profit once activated


def run_portfolio_simulation():
    # Load all trade records from results_trailing_exit_206.json
    with open(RESULTS_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    # We will simulate for Variant H (CQ + RW + HA-2) and Variant A (Baseline)
    # under Model 1 (+2% Target) and Model 2 (₹10k/₹5k Trailing)
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))

    from trailing_exit_engine import load_all_data, simulate_trade_exits, DEFAULT_31_UNIVERSE
    from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
        calculate_indicators,
        compute_heikin_ashi,
        evaluate_heikin_ashi_filter,
    )

    data_map = load_all_data()
    symbols = sorted(list(data_map.keys()))

    # Gather chronological signal events across all symbols
    print("Collecting chronological candidate events across all 206 instruments...")
    events = []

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
                rw = ((c_high - c_close) / c_range <= 0.50) if c_range > 0 else False
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                events.append({
                    "symbol": sym, "time": c_time, "direction": "LONG",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df,
                    "pass_variant_h": (cq and rw and ha2),
                })

            if confirmed_short and rvol_pass and ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close < c_open) and min_rng and (clv <= 0.60)
                rw = ((c_close - c_low) / c_range <= 0.50) if c_range > 0 else False
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                events.append({
                    "symbol": sym, "time": c_time, "direction": "SHORT",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df,
                    "pass_variant_h": (cq and rw and ha2),
                })

    # Sort events strictly chronologically
    events.sort(key=lambda x: x["time"])
    print(f"Total chronological cross events gathered: {len(events)}")

    # --------------------------------------------------------------------------
    # Chronological Simulation Routine
    # --------------------------------------------------------------------------
    def simulate_constrained_portfolio(model_key: str, use_variant_h: bool) -> Dict[str, Any]:
        cash = INITIAL_CAPITAL_RS
        peak_equity = INITIAL_CAPITAL_RS
        max_dd_rs = 0.0
        active_positions: List[Dict[str, Any]] = []
        closed_trades: List[Dict[str, Any]] = []
        skipped_capacity = 0
        skipped_margin = 0

        # Unique hourly timestamps in simulation
        all_times = sorted(list({e["time"] for e in events}))

        # Group events by timestamp
        events_by_time: Dict[pd.Timestamp, List[Dict[str, Any]]] = {}
        for e in events:
            if use_variant_h and not e["pass_variant_h"]:
                continue
            events_by_time.setdefault(e["time"], []).append(e)

        for curr_time in all_times:
            # 1. Update/Close existing active positions
            remaining_positions = []
            for pos in active_positions:
                df_sym = pos["df"]
                cur_bar_idx = pos["curr_bar_idx"] + 1
                pos["curr_bar_idx"] = cur_bar_idx
                pos["bars_held"] += 1

                if cur_bar_idx >= len(df_sym):
                    # End of data, force exit
                    exit_px = float(df_sym.iloc[-1]["close"])
                    pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
                    friction = pos["entry_px"] * pos["lot"] * 0.0007
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "DATA_END"})
                    continue

                bar = df_sym.iloc[cur_bar_idx]
                h = float(bar["high"])
                l = float(bar["low"])
                c = float(bar["close"])
                o = float(bar["open"])

                entry_px = pos["entry_px"]
                lot = pos["lot"]
                friction = entry_px * lot * 0.0007

                if pos["dir"] == "LONG":
                    peak_rs = (h - entry_px) * lot - friction
                    trough_rs = (l - entry_px) * lot - friction
                    close_rs = (c - entry_px) * lot - friction
                    sl_px = entry_px * 0.94
                    tp_px = entry_px * 1.02
                    hit_sl = (l <= sl_px)
                    hit_tp = (h >= tp_px) if "model_1" in model_key or "model_3" in model_key else False
                else:
                    peak_rs = (entry_px - l) * lot - friction
                    trough_rs = (entry_px - h) * lot - friction
                    close_rs = (entry_px - c) * lot - friction
                    sl_px = entry_px * 1.06
                    tp_px = entry_px * 0.98
                    hit_sl = (h >= sl_px)
                    hit_tp = (l <= tp_px) if "model_1" in model_key or "model_3" in model_key else False

                # Stop loss check
                if hit_sl:
                    exit_px = min(o, sl_px) if pos["dir"] == "LONG" else max(o, sl_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "STOP_LOSS"})
                    continue

                # Trailing stop check (for model 2)
                if "model_2" in model_key:
                    if peak_rs > pos["highest_profit"]:
                        pos["highest_profit"] = peak_rs

                    if not pos["trail_active"] and pos["highest_profit"] >= TRAIL_ACTIVATE_RS:
                        pos["trail_active"] = True
                        pos["trail_stop"] = max(TRAIL_FLOOR_RS, pos["highest_profit"] - TRAIL_GIVEBACK_RS)
                    elif pos["trail_active"]:
                        new_trail = pos["highest_profit"] - TRAIL_GIVEBACK_RS
                        if new_trail > pos["trail_stop"]:
                            pos["trail_stop"] = new_trail

                    if pos["trail_active"] and trough_rs <= pos["trail_stop"]:
                        needed_gross = pos["trail_stop"] + friction
                        req_px = entry_px + (needed_gross / lot) if pos["dir"] == "LONG" else entry_px - (needed_gross / lot)
                        exit_px = min(o, req_px) if pos["dir"] == "LONG" else max(o, req_px)
                        pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                        net_pnl = pnl_gross - friction
                        cash += (pos["margin"] + net_pnl)
                        closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TRAILING_STOP"})
                        continue

                # Fixed TP check (for model 1)
                if hit_tp:
                    exit_px = max(o, tp_px) if pos["dir"] == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TARGET_HIT"})
                    continue

                # Time exit (12 hours)
                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TIME_EXIT"})
                    continue

                remaining_positions.append(pos)

            active_positions = remaining_positions

            # 2. Check for new signals at curr_time
            candidates = events_by_time.get(curr_time, [])
            # Sort candidates by RVOL descending (highest volume conviction first)
            candidates.sort(key=lambda x: x["rvol"], reverse=True)

            active_symbols = {p["sym"] for p in active_positions}

            for cand in candidates:
                sym = cand["symbol"]
                if sym in active_symbols:
                    continue  # Already in position for this symbol

                if len(active_positions) >= MAX_CONCURRENT_POSITIONS:
                    skipped_capacity += 1
                    continue

                contract_val = cand["entry_px"] * cand["lot_size"]
                margin_needed = contract_val * MARGIN_REQ_PCT

                if cash < margin_needed:
                    skipped_margin += 1
                    continue

                # Open position
                cash -= margin_needed
                active_positions.append({
                    "sym": sym,
                    "dir": cand["direction"],
                    "entry_px": cand["entry_px"],
                    "lot": cand["lot_size"],
                    "margin": margin_needed,
                    "df": cand["df"],
                    "curr_bar_idx": cand["entry_idx"],
                    "bars_held": 0,
                    "highest_profit": -np.inf,
                    "trail_active": False,
                    "trail_stop": -np.inf,
                })
                active_symbols.add(sym)

            # Mark to market equity calculation
            unrealized_pnl = 0.0
            for pos in active_positions:
                df_sym = pos["df"]
                c_idx = pos["curr_bar_idx"]
                if c_idx < len(df_sym):
                    cur_c = float(df_sym.iloc[c_idx]["close"])
                    pnl_raw = (cur_c - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - cur_c) * pos["lot"]
                    unrealized_pnl += pnl_raw

            total_equity = cash + sum(p["margin"] for p in active_positions) + unrealized_pnl
            if total_equity > peak_equity:
                peak_equity = total_equity
            dd = peak_equity - total_equity
            if dd > max_dd_rs:
                max_dd_rs = dd

        # Final closeout of remaining open positions
        for pos in active_positions:
            df_sym = pos["df"]
            exit_px = float(df_sym.iloc[-1]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            friction = pos["entry_px"] * pos["lot"] * 0.0007
            net_pnl = pnl_gross - friction
            cash += (pos["margin"] + net_pnl)
            closed_trades.append({"symbol": pos["sym"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "FINAL_CLOSEOUT"})

        final_equity = cash
        net_profit_rs = final_equity - INITIAL_CAPITAL_RS
        total_pnl_pct = (net_profit_rs / INITIAL_CAPITAL_RS) * 100.0
        max_dd_pct = (max_dd_rs / INITIAL_CAPITAL_RS) * 100.0

        n_trades = len(closed_trades)
        wins = [t for t in closed_trades if t["net_pnl"] > 0]
        losses = [t for t in closed_trades if t["net_pnl"] <= 0]
        win_rate = (len(wins) / n_trades) * 100.0 if n_trades > 0 else 0.0
        gross_win = sum(t["net_pnl"] for t in wins)
        gross_loss = abs(sum(t["net_pnl"] for t in losses))
        pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

        return {
            "initial_capital_rs": INITIAL_CAPITAL_RS,
            "final_equity_rs": round(final_equity, 2),
            "net_profit_rs": round(net_profit_rs, 2),
            "return_pct": round(total_pnl_pct, 2),
            "max_drawdown_rs": round(max_dd_rs, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "total_trades": n_trades,
            "win_rate": round(win_rate, 2),
            "profit_factor": round(pf, 2),
            "skipped_capacity": skipped_capacity,
            "skipped_margin": skipped_margin,
        }

    print("\n--- Running Chronological Portfolio Simulations (Max 10 Positions, ₹50L Capital) ---")
    sim1 = simulate_constrained_portfolio(model_key="model_1", use_variant_h=True)
    sim2 = simulate_constrained_portfolio(model_key="model_2", use_variant_h=True)
    sim_base = simulate_constrained_portfolio(model_key="model_1", use_variant_h=False)

    portfolio_results = {
        "variant_h_model_1_fixed": sim1,
        "variant_h_model_2_trailing": sim2,
        "baseline_model_1_fixed": sim_base,
    }

    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_chronological_portfolio.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(portfolio_results, f, indent=2)

    print("\n" + "=" * 100)
    print("CHRONOLOGICAL CONSTRAINED PORTFOLIO RESULTS (MAX 10 POSITIONS, ₹50L CAPITAL)")
    print("=" * 100)
    print(f"{'Strategy Configuration':<36} | {'Trades':<7} | {'Win Rate':<10} | {'PF':<6} | {'Net Return':<12} | {'Net Profit ₹':<15} | {'Max DD':<10}")
    print("-" * 100)
    print(f"{'Baseline (All Signals, Model 1 Fixed)':<36} | {sim_base['total_trades']:<7} | {sim_base['win_rate']:<10.2f}% | {sim_base['profit_factor']:<6.2f} | {sim_base['return_pct']:<+11.2f}% | ₹{sim_base['net_profit_rs']:<14,.0f} | -{sim_base['max_drawdown_pct']:<9.2f}%")
    print(f"{'Variant G/H (CQ+RW+HA2, Model 1 Fixed)':<36} | {sim1['total_trades']:<7} | {sim1['win_rate']:<10.2f}% | {sim1['profit_factor']:<6.2f} | {sim1['return_pct']:<+11.2f}% | ₹{sim1['net_profit_rs']:<14,.0f} | -{sim1['max_drawdown_pct']:<9.2f}%")
    print(f"{'Variant G/H (CQ+RW+HA2, Model 2 Trail)':<36} | {sim2['total_trades']:<7} | {sim2['win_rate']:<10.2f}% | {sim2['profit_factor']:<6.2f} | {sim2['return_pct']:<+11.2f}% | ₹{sim2['net_profit_rs']:<14,.0f} | -{sim2['max_drawdown_pct']:<9.2f}%")
    print("=" * 100)


if __name__ == "__main__":
    run_portfolio_simulation()
