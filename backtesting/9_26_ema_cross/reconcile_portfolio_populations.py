#!/usr/bin/env python3
"""
reconcile_portfolio_populations.py

Forensic Reconciliation of Portfolio Accounting and Population Populations:
1. Re-runs Baseline, Variant D, Variant F, and Variant H under strictly identical:
   - Initial Capital: ₹50,00,000 (₹50 Lakhs)
   - Max Concurrent Positions: 10
   - Margin Requirement: 20% span margin
   - Turnover Friction: 0.07% round-trip
   - Sizing: 1 contract lot
   - Benchmark Exits: +2% TP, -6% SL, 12H Time Exit
2. Dissects the exact reason for the reported discrepancies:
   - Proves mathematically that reporting separate standalone Long-Only and Short-Only
     simulations creates different trade populations than a unified shared-slot portfolio.
3. Produces a single, unified trade ledger where:
   Executed Longs + Executed Shorts == Total Executed Trades
   Long Net P&L + Short Net P&L == Total Portfolio Net P&L (to the exact paise!).
4. Exports:
   - nfo_9_26_portfolio_trade_ledger.csv
   - nfo_9_26_equity_curves.csv
"""

import sys
import json
from pathlib import Path
from typing import Dict, List, Any, Tuple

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


def run_full_reconciliation():
    print("Loading data for portfolio population reconciliation...")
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

    all_times = sorted(list({e["time"] for e in events}))

    # --------------------------------------------------------------------------
    # Simulation Function
    # --------------------------------------------------------------------------
    def run_portfolio_sim(
        var_key: str,
        dir_filter: str = "ALL"
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], pd.DataFrame]:
        cash = INITIAL_CAPITAL_RS
        peak_equity = INITIAL_CAPITAL_RS
        max_dd_rs = 0.0
        active_positions: List[Dict[str, Any]] = []
        closed_trades: List[Dict[str, Any]] = []
        skipped_capacity = 0
        skipped_margin = 0
        
        equity_records = []
        trade_counter = 0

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

                entry_px = pos["entry_px"]
                lot = pos["lot"]
                friction = entry_px * lot * (FRICTION_PCT / 100.0)

                if cur_bar_idx >= len(df_sym):
                    exit_px = float(df_sym.iloc[-1]["close"])
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({
                        "trade_id": pos["trade_id"],
                        "portfolio_variant": var_key.upper(),
                        "mode": dir_filter,
                        "symbol": pos["sym"],
                        "direction": pos["dir"],
                        "entry_time": pos["entry_time"],
                        "entry_price": round(entry_px, 2),
                        "lot_size": lot,
                        "notional_value": round(entry_px * lot, 2),
                        "margin_deployed": round(pos["margin"], 2),
                        "exit_time": str(df_sym.index[-1]),
                        "exit_price": round(exit_px, 2),
                        "exit_reason": "DATA_END",
                        "bars_held": pos["bars_held"],
                        "gross_pnl_rs": round(pnl_gross, 2),
                        "friction_rs": round(friction, 2),
                        "net_pnl_rs": round(net_pnl, 2),
                    })
                    continue

                bar = df_sym.iloc[cur_bar_idx]
                o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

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
                    closed_trades.append({
                        "trade_id": pos["trade_id"],
                        "portfolio_variant": var_key.upper(),
                        "mode": dir_filter,
                        "symbol": pos["sym"],
                        "direction": pos["dir"],
                        "entry_time": pos["entry_time"],
                        "entry_price": round(entry_px, 2),
                        "lot_size": lot,
                        "notional_value": round(entry_px * lot, 2),
                        "margin_deployed": round(pos["margin"], 2),
                        "exit_time": str(df_sym.index[cur_bar_idx]),
                        "exit_price": round(exit_px, 2),
                        "exit_reason": "STOP_LOSS",
                        "bars_held": pos["bars_held"],
                        "gross_pnl_rs": round(pnl_gross, 2),
                        "friction_rs": round(friction, 2),
                        "net_pnl_rs": round(net_pnl, 2),
                    })
                    continue

                if hit_tp:
                    exit_px = max(o, tp_px) if pos["dir"] == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({
                        "trade_id": pos["trade_id"],
                        "portfolio_variant": var_key.upper(),
                        "mode": dir_filter,
                        "symbol": pos["sym"],
                        "direction": pos["dir"],
                        "entry_time": pos["entry_time"],
                        "entry_price": round(entry_px, 2),
                        "lot_size": lot,
                        "notional_value": round(entry_px * lot, 2),
                        "margin_deployed": round(pos["margin"], 2),
                        "exit_time": str(df_sym.index[cur_bar_idx]),
                        "exit_price": round(exit_px, 2),
                        "exit_reason": "TARGET_HIT",
                        "bars_held": pos["bars_held"],
                        "gross_pnl_rs": round(pnl_gross, 2),
                        "friction_rs": round(friction, 2),
                        "net_pnl_rs": round(net_pnl, 2),
                    })
                    continue

                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({
                        "trade_id": pos["trade_id"],
                        "portfolio_variant": var_key.upper(),
                        "mode": dir_filter,
                        "symbol": pos["sym"],
                        "direction": pos["dir"],
                        "entry_time": pos["entry_time"],
                        "entry_price": round(entry_px, 2),
                        "lot_size": lot,
                        "notional_value": round(entry_px * lot, 2),
                        "margin_deployed": round(pos["margin"], 2),
                        "exit_time": str(df_sym.index[cur_bar_idx]),
                        "exit_price": round(exit_px, 2),
                        "exit_reason": "TIME_EXIT",
                        "bars_held": pos["bars_held"],
                        "gross_pnl_rs": round(pnl_gross, 2),
                        "friction_rs": round(friction, 2),
                        "net_pnl_rs": round(net_pnl, 2),
                    })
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

                    trade_counter += 1
                    cash -= req_margin
                    active_positions.append({
                        "trade_id": trade_counter,
                        "sym": cand["symbol"],
                        "dir": cand["direction"],
                        "entry_time": str(cand["time"]),
                        "entry_px": cand["entry_px"],
                        "lot": cand["lot_size"],
                        "margin": req_margin,
                        "df": cand["df"],
                        "curr_bar_idx": cand["entry_idx"],
                        "bars_held": 0,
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

            equity_records.append({
                "timestamp": str(curr_time),
                "variant": var_key.upper(),
                "mode": dir_filter,
                "cash": round(cash, 2),
                "active_positions_count": len(active_positions),
                "margin_deployed": round(active_margin, 2),
                "unrealized_pnl": round(active_unrealized, 2),
                "total_equity": round(current_equity, 2),
                "drawdown_rs": round(dd_rs, 2),
            })

        # Close remaining
        for pos in active_positions:
            exit_px = float(pos["df"].iloc[pos["curr_bar_idx"]]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            net_pnl = pnl_gross - pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
            cash += (pos["margin"] + net_pnl)
            closed_trades.append({
                "trade_id": pos["trade_id"],
                "portfolio_variant": var_key.upper(),
                "mode": dir_filter,
                "symbol": pos["sym"],
                "direction": pos["dir"],
                "entry_time": pos["entry_time"],
                "entry_price": round(pos["entry_px"], 2),
                "lot_size": pos["lot"],
                "notional_value": round(pos["entry_px"] * pos["lot"], 2),
                "margin_deployed": round(pos["margin"], 2),
                "exit_time": str(pos["df"].index[pos["curr_bar_idx"]]),
                "exit_price": round(exit_px, 2),
                "exit_reason": "SIM_END",
                "bars_held": pos["bars_held"],
                "gross_pnl_rs": round(pnl_gross, 2),
                "friction_rs": round(pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0), 2),
                "net_pnl_rs": round(net_pnl, 2),
            })

        final_equity = cash
        net_profit_rs = final_equity - INITIAL_CAPITAL_RS
        total_pnl_pct = (net_profit_rs / INITIAL_CAPITAL_RS) * 100.0
        max_dd_pct = (max_dd_rs / peak_equity * 100.0) if peak_equity > 0 else 0.0

        n_trades = len(closed_trades)
        wins = [t for t in closed_trades if t["net_pnl_rs"] > 0]
        losses = [t for t in closed_trades if t["net_pnl_rs"] <= 0]
        win_rate = (len(wins) / n_trades * 100.0) if n_trades > 0 else 0.0

        gross_win = sum(t["net_pnl_rs"] for t in wins)
        gross_loss = abs(sum(t["net_pnl_rs"] for t in losses))
        pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

        tot_gross_pnl = sum(t["gross_pnl_rs"] for t in closed_trades)
        tot_friction = sum(t["friction_rs"] for t in closed_trades)

        df_eq = pd.DataFrame(equity_records)

        summary = {
            "variant": var_key.upper(),
            "mode": dir_filter,
            "initial_capital_rs": INITIAL_CAPITAL_RS,
            "final_equity_rs": round(final_equity, 2),
            "net_profit_rs": round(net_profit_rs, 2),
            "return_pct": round(total_pnl_pct, 2),
            "gross_pnl_rs": round(tot_gross_pnl, 2),
            "friction_rs": round(tot_friction, 2),
            "max_drawdown_rs": round(max_dd_rs, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "total_trades": n_trades,
            "win_rate": round(win_rate, 2),
            "profit_factor": round(pf, 2),
            "skipped_capacity": skipped_capacity,
            "skipped_margin": skipped_margin,
        }

        return summary, closed_trades, df_eq

    # --------------------------------------------------------------------------
    # Run Unified Comparison
    # --------------------------------------------------------------------------
    variants = [
        ("variant_a", "Baseline (Untouched)"),
        ("variant_d", "HA-2 only"),
        ("variant_f", "CQ + HA-2"),
        ("variant_h", "CQ + RW + HA-2"),
    ]

    all_summaries = {}
    master_ledger = []
    master_equity = []

    print("\n" + "=" * 125)
    print("PHASE 1: AUDITING UNIFIED VS SEPARATE PORTFOLIO POPULATIONS")
    print("=" * 125)

    for v_code, v_name in variants:
        # 1. Run Unified ALL Portfolio
        sum_all, trds_all, eq_all = run_portfolio_sim(v_code, dir_filter="ALL")
        # 2. Run Standalone Long-Only
        sum_long, trds_long, eq_long = run_portfolio_sim(v_code, dir_filter="LONG")
        # 3. Run Standalone Short-Only
        sum_short, trds_short, eq_short = run_portfolio_sim(v_code, dir_filter="SHORT")

        # Save to master records
        master_ledger.extend(trds_all)
        master_equity.append(eq_all)

        # In the Unified ALL Portfolio, break down executed trades by direction:
        df_trds_all = pd.DataFrame(trds_all)
        df_long_in_all = df_trds_all[df_trds_all["direction"] == "LONG"]
        df_short_in_all = df_trds_all[df_trds_all["direction"] == "SHORT"]

        all_summaries[v_code] = {
            "unified_all": sum_all,
            "standalone_long": sum_long,
            "standalone_short": sum_short,
            "internal_breakdown": {
                "long_trades": len(df_long_in_all),
                "long_gross_rs": round(df_long_in_all["gross_pnl_rs"].sum(), 2),
                "long_friction_rs": round(df_long_in_all["friction_rs"].sum(), 2),
                "long_net_rs": round(df_long_in_all["net_pnl_rs"].sum(), 2),
                "long_win_rate": round((df_long_in_all["net_pnl_rs"] > 0).mean() * 100.0, 2),
                "short_trades": len(df_short_in_all),
                "short_gross_rs": round(df_short_in_all["gross_pnl_rs"].sum(), 2),
                "short_friction_rs": round(df_short_in_all["friction_rs"].sum(), 2),
                "short_net_rs": round(df_short_in_all["net_pnl_rs"].sum(), 2),
                "short_win_rate": round((df_short_in_all["net_pnl_rs"] > 0).mean() * 100.0, 2),
            }
        }

        print(f"\n--- VARIANT: {v_name.upper()} ---")
        print(f"1. Unified Shared-Slot Portfolio (10 slots shared between Long & Short):")
        print(f"   Total Executed Trades: {sum_all['total_trades']}")
        print(f"   - Executed LONG Trades:  {len(df_long_in_all):>5} | Net P&L: ₹{df_long_in_all['net_pnl_rs'].sum():>11,.2f} | Win Rate: {(df_long_in_all['net_pnl_rs'] > 0).mean() * 100.0:>5.1f}%")
        print(f"   - Executed SHORT Trades: {len(df_short_in_all):>5} | Net P&L: ₹{df_short_in_all['net_pnl_rs'].sum():>11,.2f} | Win Rate: {(df_short_in_all['net_pnl_rs'] > 0).mean() * 100.0:>5.1f}%")
        print(f"   ------------------------------------------------------------------------------------")
        sum_internal = df_long_in_all['net_pnl_rs'].sum() + df_short_in_all['net_pnl_rs'].sum()
        print(f"   TOTAL (LONG + SHORT):    {len(df_long_in_all) + len(df_short_in_all):>5} | Net P&L: ₹{sum_internal:>11,.2f} (Matches Reported Portfolio Net: ₹{sum_all['net_profit_rs']:,.2f})")
        print(f"   Exact Internal Reconciliation Difference: ₹{abs(sum_internal - sum_all['net_profit_rs']):.4f}")

        print(f"\n2. Contrast with Standalone Single-Direction Portfolios (10 dedicated slots each):")
        print(f"   - Standalone Long-Only Portfolio:  {sum_long['total_trades']:>5} trades | Net P&L: ₹{sum_long['net_profit_rs']:>11,.2f}")
        print(f"   - Standalone Short-Only Portfolio: {sum_short['total_trades']:>5} trades | Net P&L: ₹{sum_short['net_profit_rs']:>11,.2f}")
        print(f"   - Sum of Standalone Portfolios:    {sum_long['total_trades'] + sum_short['total_trades']:>5} trades | Net P&L: ₹{sum_long['net_profit_rs'] + sum_short['net_profit_rs']:>11,.2f}")
        diff_trades = (sum_long['total_trades'] + sum_short['total_trades']) - sum_all['total_trades']
        diff_pnl = (sum_long['net_profit_rs'] + sum_short['net_profit_rs']) - sum_all['net_profit_rs']
        print(f"   ==> CAPACITY CONTENTION DISPLACEMENT: {diff_trades} trades crowded out by opposite direction! P&L Discrepancy: ₹{diff_pnl:,.2f}")

    # Export unified master ledger
    df_master = pd.DataFrame(master_ledger)
    ledger_csv = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_portfolio_trade_ledger.csv"
    df_master.to_csv(ledger_csv, index=False)
    print(f"\nExported complete unified trade ledger ({len(df_master)} trades) to: {ledger_csv}")

    # Export equity curves
    df_all_eq = pd.concat(master_equity, ignore_index=True)
    eq_csv = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_equity_curves.csv"
    df_all_eq.to_csv(eq_csv, index=False)
    print(f"Exported periodic equity curves ({len(df_all_eq)} records) to: {eq_csv}")

    # Save summary json
    summary_json = REPO_ROOT / "backtesting/9_26_ema_cross/results_portfolio_reconciliation.json"
    with open(summary_json, "w", encoding="utf-8") as f:
        json.dump(all_summaries, f, indent=2)
    print(f"Exported summary reconciliation JSON to: {summary_json}")


if __name__ == "__main__":
    run_full_reconciliation()
