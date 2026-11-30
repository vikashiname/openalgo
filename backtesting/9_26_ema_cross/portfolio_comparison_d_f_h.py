#!/usr/bin/env python3
"""
portfolio_comparison_d_f_h.py

Chronological Constrained Portfolio Simulation for Final Entry Variant Selection:
- Variant A: Baseline (Untouched)
- Variant D: HA-2 only
- Variant F: CQ + HA-2
- Variant H: CQ + RW + HA-2

Assumptions:
- Starting Capital: ₹50,00,000 (₹50 Lakhs)
- Max Concurrent Positions: 10
- Position Sizing: 1 contract lot
- Margin Requirement: 20% span margin
- Turnover Friction: 0.07% round-trip
- Exit Rule: Model 1 Benchmark (+2.0% Fixed TP, -6.0% Catastrophe SL, 12H Time Exit)
- Priority: Hourly RVOL
- Reports: Overall, Long, Short, Capital Utilization, Skipped Trades, Drawdowns.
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

INITIAL_CAPITAL_RS = 5000000.0  # ₹50 Lakhs
MAX_CONCURRENT_POSITIONS = 10
MARGIN_REQ_PCT = 0.20           # 20% margin


def run_portfolio_comparison():
    print("Loading data for portfolio comparison of D, F, H vs Baseline...")
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    data_map = load_all_data()

    symbols = sorted(list(data_map.keys()))

    events = []
    print("Extracting signals across all 206 instruments...")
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
                    "pass_variant_a": True,
                    "pass_variant_d": ha2,
                    "pass_variant_f": (cq and ha2),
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
                    "pass_variant_a": True,
                    "pass_variant_d": ha2,
                    "pass_variant_f": (cq and ha2),
                    "pass_variant_h": (cq and rw and ha2),
                })

    events.sort(key=lambda x: x["time"])
    print(f"Total chronological cross events gathered: {len(events)}")

    # --------------------------------------------------------------------------
    # Simulation Runner
    # --------------------------------------------------------------------------
    def simulate_variant(var_key: str, dir_filter: str = "ALL") -> Dict[str, Any]:
        cash = INITIAL_CAPITAL_RS
        peak_equity = INITIAL_CAPITAL_RS
        max_dd_rs = 0.0
        active_positions: List[Dict[str, Any]] = []
        closed_trades: List[Dict[str, Any]] = []
        skipped_capacity = 0
        skipped_margin = 0
        utilization_samples = []

        all_times = sorted(list({e["time"] for e in events}))
        events_by_time: Dict[pd.Timestamp, List[Dict[str, Any]]] = {}

        for e in events:
            if not e[f"pass_{var_key}"]:
                continue
            if dir_filter != "ALL" and e["direction"] != dir_filter:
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
                    exit_px = float(df_sym.iloc[-1]["close"])
                    pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
                    friction = pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "direction": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "DATA_END"})
                    continue

                bar = df_sym.iloc[cur_bar_idx]
                o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
                entry_px = pos["entry_px"]
                lot = pos["lot"]
                friction = entry_px * lot * (FRICTION_PCT / 100.0)

                if pos["dir"] == "LONG":
                    sl_px = entry_px * (1.0 - CATASTROPHE_SL_PCT / 100.0)
                    tp_px = entry_px * (1.0 + SWING_TP_PCT / 100.0)
                    hit_sl = (l <= sl_px)
                    hit_tp = (h >= tp_px)
                else:
                    sl_px = entry_px * (1.0 + CATASTROPHE_SL_PCT / 100.0)
                    tp_px = entry_px * (1.0 - SWING_TP_PCT / 100.0)
                    hit_sl = (h >= sl_px)
                    hit_tp = (l <= tp_px)

                if hit_sl:
                    exit_px = min(o, sl_px) if pos["dir"] == "LONG" else max(o, sl_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "direction": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "STOP_LOSS"})
                    continue

                if hit_tp:
                    exit_px = max(o, tp_px) if pos["dir"] == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "direction": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TARGET_HIT"})
                    continue

                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({"symbol": pos["sym"], "direction": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "TIME_EXIT"})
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

                    # Margin check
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
                    })

            # Calculate total current equity and capital utilization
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

            util_pct = (active_margin / current_equity * 100.0) if current_equity > 0 else 0.0
            utilization_samples.append(util_pct)

        # Force close remaining
        for pos in active_positions:
            exit_px = float(pos["df"].iloc[pos["curr_bar_idx"]]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            net_pnl = pnl_gross - pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
            cash += (pos["margin"] + net_pnl)
            closed_trades.append({"symbol": pos["sym"], "direction": pos["dir"], "net_pnl": net_pnl, "bars_held": pos["bars_held"], "reason": "SIM_END"})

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

        avg_utilization = np.mean(utilization_samples) if utilization_samples else 0.0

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
            "avg_capital_utilization_pct": round(avg_utilization, 2),
        }

    sim_variants = [
        ("variant_a", "Baseline (Untouched)"),
        ("variant_d", "HA-2 only"),
        ("variant_f", "CQ + HA-2"),
        ("variant_h", "CQ + RW + HA-2"),
    ]

    all_portfolio_results = {}
    print("\n" + "=" * 115)
    print("CHRONOLOGICAL CONSTRAINED PORTFOLIO COMPARISON (₹50L CAPITAL, MAX 10 POSITIONS)")
    print("=" * 115)
    print(f"{'Variant':<24} | {'Dir':<5} | {'Trades':<7} | {'Win%':<6} | {'PF':<5} | {'Net Return':<11} | {'Net Profit ₹':<14} | {'Max DD':<9} | {'Cap Skp':<7} | {'Avg Util%':<9}")
    print("-" * 115)

    for var_key, var_name in sim_variants:
        all_portfolio_results[var_key] = {}
        for d in ["ALL", "LONG", "SHORT"]:
            res = simulate_variant(var_key, dir_filter=d)
            all_portfolio_results[var_key][d] = res
            print(f"{var_name:<24} | {d:<5} | {res['total_trades']:<7} | {res['win_rate']:>5.1f}% | {res['profit_factor']:>5.2f} | {res['return_pct']:>+9.2f}% | ₹{res['net_profit_rs']:>12,.0f} | -{res['max_drawdown_pct']:>6.2f}% | {res['skipped_capacity']:<7} | {res['avg_capital_utilization_pct']:>7.1f}%")

    # Save to file
    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_portfolio_d_f_h.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(all_portfolio_results, f, indent=2)
    print(f"\nExported portfolio comparison results to: {out_file}")


if __name__ == "__main__":
    run_portfolio_comparison()
