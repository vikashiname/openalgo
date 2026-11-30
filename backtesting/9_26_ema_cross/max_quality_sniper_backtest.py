#!/usr/bin/env python3
"""
max_quality_sniper_backtest.py

Quantitative Evaluation of Maximum Signal Quality ("A+ Sniper") Filters:
1. Baseline A: Original 9/26 EMA Cross + MACD + RVOL 0.80 + Daily EMA 50
2. Variant F (Champion): Baseline + Candle Quality (CLV 0.40/0.60, 0.25 ATR) + HA-2
3. Candidate F1 (PDH/PDL Break): Variant F + (Long Close > PDH / Short Close < PDL)
4. Candidate F2 (High RVOL >= 1.50): Variant F + Prior RVOL >= 1.50
5. Candidate F3 (ADX Trend >= 22): Variant F + ADX(14) >= 22
6. Candidate F4 (Dominant CLV 0.65/0.35 + Wick <= 30%): Variant F + Strict Dominant Close
7. Candidate F5 (Sniper Breakout + Vol): Variant F + (PDH/PDL Break) + RVOL >= 1.50
8. Candidate F6 (Sniper Master - All Filters): Variant F + (PDH/PDL Break) + RVOL >= 1.50 + ADX >= 22

Evaluates across all 206 NFO instruments (1,015,171 hourly bars, Oct 2023 - Nov 2026).
"""

import sys
import json
import time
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
MARGIN_REQ_PCT = 0.20


def compute_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Computes lookahead-free Wilder's ADX(14)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    prev_high = high.shift(1)
    prev_low = low.shift(1)

    tr = np.maximum(high - low, np.maximum((high - prev_close).abs(), (low - prev_close).abs()))
    plus_dm = np.where((high - prev_high > prev_low - low) & (high - prev_high > 0), high - prev_high, 0.0)
    minus_dm = np.where((prev_low - low > high - prev_high) & (prev_low - low > 0), prev_low - low, 0.0)

    tr_smooth = pd.Series(tr, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean()
    plus_dm_smooth = pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean()
    minus_dm_smooth = pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean()

    plus_di = 100.0 * (plus_dm_smooth / tr_smooth)
    minus_di = 100.0 * (minus_dm_smooth / tr_smooth)

    di_sum = plus_di + minus_di
    dx = 100.0 * ((plus_di - minus_di).abs() / np.where(di_sum == 0, 1.0, di_sum))
    adx = dx.ewm(alpha=1.0 / period, adjust=False).mean()
    return adx


def compute_pdh_pdl(df: pd.DataFrame) -> Tuple[pd.Series, pd.Series]:
    """Computes lookahead-free Previous Day High and Low."""
    daily = df.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    daily_shifted = daily.shift(1)
    date_key = df.index.normalize()
    pdh = pd.Series(date_key.map(daily_shifted["high"]), index=df.index).ffill()
    pdl = pd.Series(date_key.map(daily_shifted["low"]), index=df.index).ffill()
    return pdh, pdl


def run_sniper_backtest():
    start_time = time.time()
    print("Loading data for all 206 NFO instruments...")
    df_lots = pd.read_csv(LOT_SIZE_FILE)
    lot_map = dict(zip(df_lots["underlying_symbol"], df_lots["current_lot_size"]))
    data_map = load_all_data()
    symbols = sorted(list(data_map.keys()))

    events = []
    print("Extracting signals with Maximum Quality filter tags...")

    for sym in symbols:
        raw_df = data_map[sym]
        df = calculate_indicators(raw_df)
        df_ha = compute_heikin_ashi(df)
        df["adx14"] = compute_adx(df)
        df["pdh"], df["pdl"] = compute_pdh_pdl(df)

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
            c_adx = float(c_bar.get("adx14", 0.0))
            c_pdh = float(c_bar.get("pdh", 0.0))
            c_pdl = float(c_bar.get("pdl", 0.0))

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

                # Quality Filters
                pass_pdh = (c_close > c_pdh) if c_pdh > 0 else False
                pass_high_rvol = (prior_rvol >= 1.50)
                pass_adx = (c_adx >= 22.0)
                pass_dominant_clv = (c_close > c_open) and min_rng and (clv >= 0.65) and (((c_high - c_close) / c_range <= 0.30) if c_range > 0 else False)

                events.append({
                    "symbol": sym, "time": c_time, "direction": "LONG",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df,
                    "pass_variant_a": True,
                    "pass_variant_f": (cq and ha2),
                    "pass_candidate_f1_pdh": (cq and ha2 and pass_pdh),
                    "pass_candidate_f2_rvol15": (cq and ha2 and pass_high_rvol),
                    "pass_candidate_f3_adx22": (cq and ha2 and pass_adx),
                    "pass_candidate_f4_dominant": (pass_dominant_clv and ha2),
                    "pass_candidate_f5_sniper_vol": (cq and ha2 and pass_pdh and pass_high_rvol),
                    "pass_candidate_f6_sniper_master": (cq and ha2 and pass_pdh and pass_high_rvol and pass_adx),
                })

            if confirmed_short and rvol_pass and ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                df_ha_slice = df_ha.iloc[: i + 1]
                c_range = c_high - c_low
                min_rng = (c_range >= 0.25 * c_atr) if c_atr > 0 else False
                clv = (c_close - c_low) / c_range if c_range > 0 else 0.5
                cq = (c_close < c_open) and min_rng and (clv <= 0.60)
                ha2, _, _ = evaluate_heikin_ashi_filter(df_ha_slice, direction="SHORT", variant="HA-2")

                # Quality Filters
                pass_pdl = (c_close < c_pdl) if c_pdl > 0 else False
                pass_high_rvol = (prior_rvol >= 1.50)
                pass_adx = (c_adx >= 22.0)
                pass_dominant_clv = (c_close < c_open) and min_rng and (clv <= 0.35) and (((c_close - c_low) / c_range <= 0.30) if c_range > 0 else False)

                events.append({
                    "symbol": sym, "time": c_time, "direction": "SHORT",
                    "entry_idx": i, "entry_px": c_close, "lot_size": lot,
                    "rvol": prior_rvol, "df": df,
                    "pass_variant_a": True,
                    "pass_variant_f": (cq and ha2),
                    "pass_candidate_f1_pdh": (cq and ha2 and pass_pdl),
                    "pass_candidate_f2_rvol15": (cq and ha2 and pass_high_rvol),
                    "pass_candidate_f3_adx22": (cq and ha2 and pass_adx),
                    "pass_candidate_f4_dominant": (pass_dominant_clv and ha2),
                    "pass_candidate_f5_sniper_vol": (cq and ha2 and pass_pdl and pass_high_rvol),
                    "pass_candidate_f6_sniper_master": (cq and ha2 and pass_pdl and pass_high_rvol and pass_adx),
                })

    events.sort(key=lambda x: x["time"])
    all_times = sorted(list({e["time"] for e in events}))
    print(f"Total events gathered: {len(events)} (Unique times: {len(all_times)})")

    # --------------------------------------------------------------------------
    # Simulation Functions
    # --------------------------------------------------------------------------
    def simulate_variant(var_key: str) -> Dict[str, Any]:
        """Runs unconstrained individual trade simulation AND ₹50L portfolio simulation."""
        active_events = [e for e in events if e[f"pass_{var_key}"]]
        n_signals = len(active_events)
        if n_signals == 0:
            return {"variant": var_key, "signals": 0}

        # 1. Unconstrained Trade Simulation
        uncon_trades = []
        for e in active_events:
            df_sym = e["df"]
            start_i = e["entry_idx"]
            entry_px = e["entry_px"]
            lot = e["lot_size"]
            direction = e["direction"]
            friction = entry_px * lot * (FRICTION_PCT / 100.0)

            closed = False
            for offset in range(1, 13):
                cur_i = start_i + offset
                if cur_i >= len(df_sym):
                    exit_px = float(df_sym.iloc[-1]["close"])
                    gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    uncon_trades.append({"net_pnl": gross - friction, "dir": direction, "time": str(e["time"]), "reason": "DATA_END"})
                    closed = True
                    break
                bar = df_sym.iloc[cur_i]
                o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

                if direction == "LONG":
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
                    exit_px = min(o, sl_px) if direction == "LONG" else max(o, sl_px)
                    gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    uncon_trades.append({"net_pnl": gross - friction, "dir": direction, "time": str(e["time"]), "reason": "STOP_LOSS"})
                    closed = True
                    break
                if hit_tp:
                    exit_px = max(o, tp_px) if direction == "LONG" else min(o, tp_px)
                    gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    uncon_trades.append({"net_pnl": gross - friction, "dir": direction, "time": str(e["time"]), "reason": "TARGET_HIT"})
                    closed = True
                    break
                if offset == 12:
                    exit_px = c
                    gross = (exit_px - entry_px) * lot if direction == "LONG" else (entry_px - exit_px) * lot
                    uncon_trades.append({"net_pnl": gross - friction, "dir": direction, "time": str(e["time"]), "reason": "TIME_EXIT"})
                    closed = True
                    break

        # Unconstrained stats
        uncon_n = len(uncon_trades)
        uncon_wins = [t for t in uncon_trades if t["net_pnl"] > 0]
        uncon_losses = [t for t in uncon_trades if t["net_pnl"] <= 0]
        uncon_wr = (len(uncon_wins) / uncon_n * 100.0) if uncon_n > 0 else 0.0
        gwin = sum(t["net_pnl"] for t in uncon_wins)
        gloss = abs(sum(t["net_pnl"] for t in uncon_losses))
        uncon_pf = (gwin / gloss) if gloss > 0 else (99.0 if gwin > 0 else 0.0)
        uncon_net = sum(t["net_pnl"] for t in uncon_trades)

        # 2. Chronological Portfolio Simulation (₹50L Capital, Max 10 slots)
        events_by_time = {}
        for e in active_events:
            events_by_time.setdefault(e["time"], []).append(e)

        cash = INITIAL_CAPITAL_RS
        peak_equity = INITIAL_CAPITAL_RS
        max_dd_rs = 0.0
        active_positions = []
        port_closed = []
        skipped_capacity = 0

        for curr_time in all_times:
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
                    port_closed.append({"net_pnl": net_pnl, "dir": pos["dir"], "time": pos["entry_time"], "reason": "DATA_END"})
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
                    port_closed.append({"net_pnl": net_pnl, "dir": pos["dir"], "time": pos["entry_time"], "reason": "STOP_LOSS"})
                    continue

                if hit_tp:
                    exit_px = max(o, tp_px) if pos["dir"] == "LONG" else min(o, tp_px)
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    port_closed.append({"net_pnl": net_pnl, "dir": pos["dir"], "time": pos["entry_time"], "reason": "TARGET_HIT"})
                    continue

                if pos["bars_held"] >= 12:
                    exit_px = c
                    pnl_gross = (exit_px - entry_px) * lot if pos["dir"] == "LONG" else (entry_px - exit_px) * lot
                    net_pnl = pnl_gross - friction
                    cash += (pos["margin"] + net_pnl)
                    port_closed.append({"net_pnl": net_pnl, "dir": pos["dir"], "time": pos["entry_time"], "reason": "TIME_EXIT"})
                    continue

                rem.append(pos)
            active_positions = rem

            cands = events_by_time.get(curr_time, [])
            if cands:
                cands.sort(key=lambda x: x["rvol"], reverse=True)
                for cand in cands:
                    if len(active_positions) >= MAX_CONCURRENT_POSITIONS:
                        skipped_capacity += 1
                        continue
                    req_margin = cand["entry_px"] * cand["lot_size"] * MARGIN_REQ_PCT
                    if cash < req_margin:
                        continue

                    cash -= req_margin
                    active_positions.append({
                        "sym": cand["symbol"], "dir": cand["direction"], "entry_time": str(cand["time"]),
                        "entry_px": cand["entry_px"], "lot": cand["lot_size"], "margin": req_margin,
                        "df": cand["df"], "curr_bar_idx": cand["entry_idx"], "bars_held": 0,
                    })

            # Track peak equity and drawdown
            active_margin = sum(p["margin"] for p in active_positions)
            active_unrealized = 0.0
            for p in active_positions:
                cur_close = float(p["df"].iloc[p["curr_bar_idx"]]["close"])
                unreal_gross = (cur_close - p["entry_px"]) * p["lot"] if p["dir"] == "LONG" else (p["entry_px"] - cur_close) * p["lot"]
                active_unrealized += (unreal_gross - p["entry_px"] * p["lot"] * (FRICTION_PCT / 100.0))

            cur_eq = cash + active_margin + active_unrealized
            if cur_eq > peak_equity: peak_equity = cur_eq
            dd = peak_equity - cur_eq
            if dd > max_dd_rs: max_dd_rs = dd

        # Close remaining
        for pos in active_positions:
            exit_px = float(pos["df"].iloc[pos["curr_bar_idx"]]["close"])
            pnl_gross = (exit_px - pos["entry_px"]) * pos["lot"] if pos["dir"] == "LONG" else (pos["entry_px"] - exit_px) * pos["lot"]
            net_pnl = pnl_gross - pos["entry_px"] * pos["lot"] * (FRICTION_PCT / 100.0)
            cash += (pos["margin"] + net_pnl)
            port_closed.append({"net_pnl": net_pnl, "dir": pos["dir"], "time": pos["entry_time"], "reason": "SIM_END"})

        port_n = len(port_closed)
        port_wins = [t for t in port_closed if t["net_pnl"] > 0]
        port_losses = [t for t in port_closed if t["net_pnl"] <= 0]
        port_wr = (len(port_wins) / port_n * 100.0) if port_n > 0 else 0.0
        p_gwin = sum(t["net_pnl"] for t in port_wins)
        p_gloss = abs(sum(t["net_pnl"] for t in port_losses))
        port_pf = (p_gwin / p_gloss) if p_gloss > 0 else (99.0 if p_gwin > 0 else 0.0)
        port_net = sum(t["net_pnl"] for t in port_closed)
        port_roi = (port_net / INITIAL_CAPITAL_RS) * 100.0
        port_dd_pct = (max_dd_rs / peak_equity * 100.0) if peak_equity > 0 else 0.0

        longs = [t for t in port_closed if t["dir"] == "LONG"]
        shorts = [t for t in port_closed if t["dir"] == "SHORT"]
        long_net = sum(t["net_pnl"] for t in longs)
        short_net = sum(t["net_pnl"] for t in shorts)
        long_wr = (sum(1 for t in longs if t["net_pnl"] > 0) / len(longs) * 100.0) if longs else 0.0
        short_wr = (sum(1 for t in shorts if t["net_pnl"] > 0) / len(shorts) * 100.0) if shorts else 0.0

        return {
            "variant": var_key,
            "total_signals": n_signals,
            # Unconstrained Trade Metrics
            "unconstrained_trades": uncon_n,
            "unconstrained_win_rate": round(uncon_wr, 2),
            "unconstrained_profit_factor": round(uncon_pf, 2),
            "unconstrained_net_profit_rs": round(uncon_net, 2),
            # Portfolio Metrics (₹50L, 10 slots)
            "portfolio_trades": port_n,
            "portfolio_win_rate": round(port_wr, 2),
            "portfolio_profit_factor": round(port_pf, 2),
            "portfolio_net_profit_rs": round(port_net, 2),
            "portfolio_roi_pct": round(port_roi, 2),
            "portfolio_max_dd_rs": round(max_dd_rs, 2),
            "portfolio_max_dd_pct": round(port_dd_pct, 2),
            "skipped_capacity": skipped_capacity,
            # Directional breakdown
            "long_trades": len(longs),
            "long_win_rate": round(long_wr, 2),
            "long_net_rs": round(long_net, 2),
            "short_trades": len(shorts),
            "short_win_rate": round(short_wr, 2),
            "short_net_rs": round(short_net, 2),
        }

    VARIANTS = {
        "variant_a": "Baseline A (Raw 9/26 + RVOL 0.80)",
        "variant_f": "Variant F (Champion: CQ + HA-2)",
        "candidate_f1_pdh": "Candidate F1 (Variant F + PDH/PDL Break)",
        "candidate_f2_rvol15": "Candidate F2 (Variant F + RVOL >= 1.50)",
        "candidate_f3_adx22": "Candidate F3 (Variant F + ADX >= 22)",
        "candidate_f4_dominant": "Candidate F4 (Variant F + Dominant CLV 0.65/0.35)",
        "candidate_f5_sniper_vol": "Candidate F5 (Variant F + PDH/PDL + RVOL >= 1.50)",
        "candidate_f6_sniper_master": "Candidate F6 (A+ Sniper Master: PDH/PDL + RVOL 1.50 + ADX 22)",
    }

    results = {}
    print("\n" + "=" * 140)
    print("MAXIMUM SIGNAL QUALITY COMPARISON ACROSS ALL 206 NFO STOCK FUTURES (36 MONTHS)")
    print("=" * 140)
    print(f"{'Variant / Quality Filter':<42} | {'Signals':<7} | {'Port Trades':<11} | {'Win%':<6} | {'PF':<5} | {'Net Profit ₹':<13} | {'ROI%':<7} | {'Max DD%':<7} | {'Long ₹':<11} | {'Short ₹':<11}")
    print("-" * 140)

    for v_key, label in VARIANTS.items():
        res = simulate_variant(v_key)
        results[v_key] = {"label": label, **res}
        print(f"{label:<42} | {res['total_signals']:<7} | {res['portfolio_trades']:<11} | {res['portfolio_win_rate']:>5.1f}% | {res['portfolio_profit_factor']:>5.2f} | ₹{res['portfolio_net_profit_rs']:>11,.0f} | {res['portfolio_roi_pct']:>+6.1f}% | -{res['portfolio_max_dd_pct']:>5.2f}% | ₹{res['long_net_rs']:>9,.0f} | ₹{res['short_net_rs']:>9,.0f}")

    out_file = REPO_ROOT / "backtesting/9_26_ema_cross/results_max_quality_sniper.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    elapsed = time.time() - start_time
    print(f"\nExecution finished in {elapsed:.1f}s. Results exported to: {out_file}")


if __name__ == "__main__":
    run_sniper_backtest()
