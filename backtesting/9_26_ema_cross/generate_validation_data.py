#!/usr/bin/env python3
"""
generate_validation_data.py

Generates the forensic audit artifacts for the Final Validation Gate:
1. backtesting/9_26_ema_cross/nfo_9_26_population_bridge.csv
2. backtesting/9_26_ema_cross/nfo_9_26_per_instrument_validation.csv
3. backtesting/9_26_ema_cross/nfo_9_26_intrabar_ambiguity_audit.csv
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

INITIAL_CAPITAL_RS = 5000000.0
MAX_CONCURRENT_POSITIONS = 10
MARGIN_REQ_PCT = 0.20

def main():
    print("Loading data for all 206 NFO instruments...")
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    data_map = load_all_data()
    symbols = sorted(list(data_map.keys()))

    # 1. Extract signals and instrument stats
    all_events = []
    var_f_events = []
    inst_stats = {}

    for sym in symbols:
        raw_df = data_map[sym]
        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        n = len(df)
        lot = lot_map.get(sym, 500)

        inst_stats[sym] = {
            "symbol": sym,
            "lot_size": lot,
            "total_bars": n,
            "start_date": str(df.index[0]) if n > 0 else "",
            "end_date": str(df.index[-1]) if n > 0 else "",
            "baseline_signals": 0,
            "variant_f_signals": 0,
        }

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
                inst_stats[sym]["baseline_signals"] += 1
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close > c_open) and min_rng and (clv >= 0.40)
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="LONG", variant="HA-2")

                event_dict = {
                    "symbol": sym, "time": c_time, "direction": "LONG",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df, "pass_variant_f": (cq and ha2),
                }
                all_events.append(event_dict)
                if cq and ha2:
                    var_f_events.append(event_dict)
                    inst_stats[sym]["variant_f_signals"] += 1

            if confirmed_short and rvol_pass and ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                inst_stats[sym]["baseline_signals"] += 1
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close < c_open) and min_rng and (clv <= 0.60)
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                event_dict = {
                    "symbol": sym, "time": c_time, "direction": "SHORT",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df, "pass_variant_f": (cq and ha2),
                }
                all_events.append(event_dict)
                if cq and ha2:
                    var_f_events.append(event_dict)
                    inst_stats[sym]["variant_f_signals"] += 1

    all_events.sort(key=lambda x: x["time"])
    var_f_events.sort(key=lambda x: x["time"])

    times_all = sorted(list({e["time"] for e in all_events}))
    times_f_only = sorted(list({e["time"] for e in var_f_events}))

    print(f"Total baseline events: {len(all_events)} (Unique times: {len(times_all)})")
    print(f"Total Variant F events: {len(var_f_events)} (Unique times: {len(times_f_only)})")

    # --------------------------------------------------------------------------
    # Run simulation A: Reconcile Population (uses times_all)
    # --------------------------------------------------------------------------
    def run_sim(time_sequence, event_list, filter_f=True):
        events_by_time = {}
        for e in event_list:
            if filter_f and not e["pass_variant_f"]: continue
            events_by_time.setdefault(e["time"], []).append(e)

        cash = INITIAL_CAPITAL_RS
        active_positions = []
        closed_trades = []
        executed_signal_keys = set()
        skipped_signal_keys = set()

        for curr_time in time_sequence:
            rem = []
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
                        "sym": pos["sym"], "dir": pos["dir"], "entry_time": pos["entry_time"],
                        "exit_time": str(df_sym.index[-1]), "exit_px": exit_px, "net_pnl": net_pnl,
                        "gross_pnl": pnl_gross, "friction": friction, "bars_held": pos["bars_held"],
                        "reason": "DATA_END"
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
                        "sym": pos["sym"], "dir": pos["dir"], "entry_time": pos["entry_time"],
                        "exit_time": str(df_sym.index[cur_bar_idx]), "exit_px": exit_px, "net_pnl": net_pnl,
                        "gross_pnl": pnl_gross, "friction": friction, "bars_held": pos["bars_held"],
                        "reason": "STOP_LOSS"
                    })
                    continue

                if hit_tp:
                    exit_px = max(o, tp_px) if pos["dir"] == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({
                        "sym": pos["sym"], "dir": pos["dir"], "entry_time": pos["entry_time"],
                        "exit_time": str(df_sym.index[cur_bar_idx]), "exit_px": exit_px, "net_pnl": net_pnl,
                        "gross_pnl": pnl_gross, "friction": friction, "bars_held": pos["bars_held"],
                        "reason": "TARGET_HIT"
                    })
                    continue

                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    closed_trades.append({
                        "sym": pos["sym"], "dir": pos["dir"], "entry_time": pos["entry_time"],
                        "exit_time": str(df_sym.index[cur_bar_idx]), "exit_px": exit_px, "net_pnl": net_pnl,
                        "gross_pnl": pnl_gross, "friction": friction, "bars_held": pos["bars_held"],
                        "reason": "TIME_EXIT"
                    })
                    continue

                rem.append(pos)
            active_positions = rem

            cands = events_by_time.get(curr_time, [])
            if cands:
                cands.sort(key=lambda x: x["rvol"], reverse=True)
                for cand in cands:
                    sig_key = (cand["symbol"], str(cand["time"]), cand["direction"])
                    if len(active_positions) >= MAX_CONCURRENT_POSITIONS:
                        skipped_signal_keys.add(sig_key)
                        continue
                    req_margin = cand["entry_px"] * cand["lot_size"] * MARGIN_REQ_PCT
                    if cash < req_margin:
                        skipped_signal_keys.add(sig_key)
                        continue

                    cash -= req_margin
                    executed_signal_keys.add(sig_key)
                    active_positions.append({
                        "sym": cand["symbol"], "dir": cand["direction"], "entry_time": str(cand["time"]),
                        "entry_px": cand["entry_px"], "lot": cand["lot_size"], "margin": req_margin,
                        "df": cand["df"], "curr_bar_idx": cand["entry_idx"], "bars_held": 0,
                    })

        for pos in active_positions:
            exit_px = float(pos["df"].iloc[pos["curr_bar_idx"]]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            net_pnl = pnl_gross - pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
            closed_trades.append({
                "sym": pos["sym"], "dir": pos["dir"], "entry_time": pos["entry_time"],
                "exit_time": str(pos["df"].index[pos["curr_bar_idx"]]), "exit_px": exit_px, "net_pnl": net_pnl,
                "gross_pnl": pnl_gross, "friction": pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0),
                "bars_held": pos["bars_held"], "reason": "SIM_END"
            })

        return closed_trades, executed_signal_keys, skipped_signal_keys

    print("Running simulation with times_all (reconcile_portfolio_populations)...")
    trades_rec, exec_rec, skip_rec = run_sim(times_all, all_events, filter_f=True)

    print("Running simulation with times_f_only (validate_trailing_portfolio_configs)...")
    trades_val, exec_val, skip_val = run_sim(times_f_only, var_f_events, filter_f=False)

    print(f"Simulation A (reconcile): {len(trades_rec)} trades, Executed keys: {len(exec_rec)}, Skipped keys: {len(skip_rec)}")
    print(f"Simulation B (validate):  {len(trades_val)} trades, Executed keys: {len(exec_val)}, Skipped keys: {len(skip_val)}")

    # --------------------------------------------------------------------------
    # Produce Deliverable 2: nfo_9_26_population_bridge.csv
    # --------------------------------------------------------------------------
    trade_map_rec = {(t["sym"], t["entry_time"], t["dir"]): t for t in trades_rec}
    trade_map_val = {(t["sym"], t["entry_time"], t["dir"]): t for t in trades_val}

    bridge_rows = []
    for idx, e in enumerate(var_f_events):
        sig_key = (e["symbol"], str(e["time"]), e["direction"])
        in_rec = sig_key in exec_rec
        in_val = sig_key in exec_val

        if in_rec and in_val:
            status = "EXECUTED_BOTH"
        elif in_rec and not in_val:
            status = "EXECUTED_RECONCILE_ONLY_CROWDED_IN_VAL"
        elif not in_rec and in_val:
            status = "EXECUTED_VAL_ONLY"
        else:
            status = "SKIPPED_CAPACITY_BOTH"

        t_rec = trade_map_rec.get(sig_key, {})
        t_val = trade_map_val.get(sig_key, {})

        bridge_rows.append({
            "signal_id": idx + 1,
            "symbol": e["symbol"],
            "entry_time": str(e["time"]),
            "direction": e["direction"],
            "entry_price": round(e["entry_px"], 2),
            "lot_size": e["lot_size"],
            "rvol": round(e["rvol"], 2),
            "bridge_status": status,
            "in_reconcile_portfolio": in_rec,
            "in_trailing_val_portfolio": in_val,
            "exit_reason_reconcile": t_rec.get("reason", "SKIPPED_CAPACITY"),
            "net_pnl_reconcile_rs": round(t_rec.get("net_pnl", 0.0), 2) if in_rec else 0.0,
            "bars_held_reconcile": t_rec.get("bars_held", 0) if in_rec else 0,
            "exit_reason_trailing_val": t_val.get("reason", "SKIPPED_CAPACITY"),
            "net_pnl_trailing_val_rs": round(t_val.get("net_pnl", 0.0), 2) if in_val else 0.0,
            "bars_held_trailing_val": t_val.get("bars_held", 0) if in_val else 0,
        })

    df_bridge = pd.DataFrame(bridge_rows)
    bridge_path = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_population_bridge.csv"
    df_bridge.to_csv(bridge_path, index=False)
    print(f"Exported population bridge to {bridge_path} ({len(df_bridge)} rows)")
    print("Bridge Status Breakdown:")
    print(df_bridge["bridge_status"].value_counts())

    # --------------------------------------------------------------------------
    # Produce Deliverable 3: nfo_9_26_per_instrument_validation.csv
    # --------------------------------------------------------------------------
    per_inst_rows = []
    # Use trade_map_rec (the canonical 1,878 trades ledger)
    for sym in symbols:
        sym_trades = [t for t in trades_rec if t["sym"] == sym]
        n_tr = len(sym_trades)
        wins = [t for t in sym_trades if t["net_pnl"] > 0]
        losses = [t for t in sym_trades if t["net_pnl"] <= 0]
        longs = [t for t in sym_trades if t["dir"] == "LONG"]
        shorts = [t for t in sym_trades if t["dir"] == "SHORT"]

        gross = sum(t["gross_pnl"] for t in sym_trades)
        fric = sum(t["friction"] for t in sym_trades)
        net = sum(t["net_pnl"] for t in sym_trades)
        win_rate = (len(wins) / n_tr * 100.0) if n_tr > 0 else 0.0
        g_win = sum(t["net_pnl"] for t in wins)
        g_loss = abs(sum(t["net_pnl"] for t in losses))
        pf = (g_win / g_loss) if g_loss > 0 else (99.0 if g_win > 0 else 0.0)

        # Max drawdown for instrument
        cum_pnl = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in sym_trades:
            cum_pnl += t["net_pnl"]
            if cum_pnl > peak: peak = cum_pnl
            dd = peak - cum_pnl
            if dd > max_dd: max_dd = dd

        info = inst_stats[sym]
        per_inst_rows.append({
            "symbol": sym,
            "lot_size": info["lot_size"],
            "total_bars": info["total_bars"],
            "start_date": info["start_date"],
            "end_date": info["end_date"],
            "baseline_signals": info["baseline_signals"],
            "variant_f_signals": info["variant_f_signals"],
            "executed_trades": n_tr,
            "long_trades": len(longs),
            "short_trades": len(shorts),
            "win_trades": len(wins),
            "loss_trades": len(losses),
            "win_rate_pct": round(win_rate, 2),
            "gross_pnl_rs": round(gross, 2),
            "friction_rs": round(fric, 2),
            "net_pnl_rs": round(net, 2),
            "max_drawdown_rs": round(max_dd, 2),
            "profit_factor": round(pf, 2),
        })

    df_per_inst = pd.DataFrame(per_inst_rows)
    per_inst_path = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_per_instrument_validation.csv"
    df_per_inst.to_csv(per_inst_path, index=False)
    print(f"Exported per-instrument validation to {per_inst_path} ({len(df_per_inst)} instruments)")

    # --------------------------------------------------------------------------
    # Produce Deliverable 4: nfo_9_26_intrabar_ambiguity_audit.csv
    # --------------------------------------------------------------------------
    # Audit trailing model exits under ₹10k activation / ₹5k giveback
    # Examine every trade in Variant F to identify how many hit activation and stop on the same bar
    ambiguity_rows = []
    trail_act_rs = 10000.0
    trail_gb_rs = 5000.0
    trail_floor_rs = 5000.0

    trade_id = 0
    for e in var_f_events:
        trade_id += 1
        sym = e["symbol"]
        df_sym = e["df"]
        lot = e["lot_size"]
        direction = e["direction"]
        entry_px = e["entry_px"]
        start_idx = e["entry_idx"]
        friction = entry_px * lot * (FRICTION_PCT / 100.0)

        highest_profit = -np.inf
        trail_active = False
        trail_stop = -np.inf

        for bar_offset in range(1, 13):
            cur_idx = start_idx + bar_offset
            if cur_idx >= len(df_sym):
                break
            bar = df_sym.iloc[cur_idx]
            o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

            if direction == "LONG":
                peak_gross = (h - entry_px) * lot
                trough_gross = (l - entry_px) * lot
                close_gross = (c - entry_px) * lot
                sl_px = entry_px * (1.0 - CATASTROPHE_SL_PCT / 100.0)
                hit_sl = (l <= sl_px)
                is_bull = (c >= o)
            else:
                peak_gross = (entry_px - l) * lot
                trough_gross = (entry_px - h) * lot
                close_gross = (entry_px - c) * lot
                sl_px = entry_px * (1.0 + CATASTROPHE_SL_PCT / 100.0)
                hit_sl = (h >= sl_px)
                is_bull = (c <= o)

            peak_net = peak_gross - friction
            trough_net = trough_gross - friction
            close_net = close_gross - friction

            if hit_sl:
                # Stop loss
                break

            # Trailing stop evaluation
            activated_this_bar = False
            hit_this_bar = False

            if not trail_active:
                if peak_net >= trail_act_rs:
                    trail_active = True
                    activated_this_bar = True
                    highest_profit = peak_net
                    trail_stop = max(trail_floor_rs, peak_net - trail_gb_rs)

                    # Check breach on same bar
                    # Strict sequence: bull candle assumes High came after Low, so breach only if close <= stop
                    # Bear candle: Low came after High, so breach only if close <= stop (in trade dir)
                    if is_bull:
                        hit_this_bar = (close_net <= trail_stop)
                    else:
                        hit_this_bar = (close_net <= trail_stop)
            else:
                if peak_net > highest_profit:
                    highest_profit = peak_net
                    new_trail = highest_profit - trail_gb_rs
                    if new_trail > trail_stop:
                        trail_stop = new_trail

                if trough_net <= trail_stop:
                    hit_this_bar = True

            if activated_this_bar or hit_this_bar:
                # Classify ambiguity
                if activated_this_bar and hit_this_bar:
                    cat = "SAME_BAR_SYNTHETIC_PATH_DEPENDENT"
                    desc = "Activation threshold and exit threshold touched within same 1-hour bar. Outcome depends on whether High occurred before Low."
                elif hit_this_bar:
                    # Activated previously, hit now
                    if (open_px := o) and ((open_px - entry_px)*lot - friction <= trail_stop if direction=="LONG" else (entry_px - open_px)*lot - friction <= trail_stop):
                        cat = "CONFIRMED_AT_BAR_OPEN"
                        desc = "Bar opened below trailing stop price; unambiguous fill."
                    else:
                        cat = "CONFIRMED_SUBSEQUENT_BAR_RANGE"
                        desc = "Trail was active prior to bar open; bar low breached stop. Unambiguous unless conflicting catastrophe SL."
                else:
                    cat = "ACTIVATED_SURVIVED_BAR"
                    desc = "Activated during bar and closed above trailing stop."

                ambiguity_rows.append({
                    "trade_id": trade_id,
                    "symbol": sym,
                    "direction": direction,
                    "entry_time": str(df_sym.index[start_idx]),
                    "bar_time": str(df_sym.index[cur_idx]),
                    "bars_since_entry": bar_offset,
                    "open": o, "high": h, "low": l, "close": c,
                    "peak_net_rs": round(peak_net, 2),
                    "trough_net_rs": round(trough_net, 2),
                    "close_net_rs": round(close_net, 2),
                    "highest_profit_rs": round(highest_profit, 2),
                    "trail_stop_rs": round(trail_stop, 2),
                    "activated_this_bar": activated_this_bar,
                    "hit_this_bar": hit_this_bar,
                    "ambiguity_category": cat,
                    "audit_description": desc,
                })

            if hit_this_bar:
                break

    df_ambiguity = pd.DataFrame(ambiguity_rows)
    ambiguity_path = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_intrabar_ambiguity_audit.csv"
    df_ambiguity.to_csv(ambiguity_path, index=False)
    print(f"Exported intrabar ambiguity audit to {ambiguity_path} ({len(df_ambiguity)} events)")
    print("Ambiguity Categories Breakdown:")
    print(df_ambiguity["ambiguity_category"].value_counts())

if __name__ == "__main__":
    main()
