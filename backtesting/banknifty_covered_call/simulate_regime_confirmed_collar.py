#!/usr/bin/env python3
"""
================================================================================
BANKNIFTY REGIME-CONFIRMED DEFENSIVE COLLAR (V2.2.0) SIMULATION & VALIDATION
Location: backtesting/banknifty_covered_call/simulate_regime_confirmed_collar.py
================================================================================
Compares:
  1. Baseline V2.1.0 (40-EMA, 0.20 CE, 0.05 PE, 75% Decay Roll + Option A Safe Roll-Down)
  2. Regime-Confirmed V2.2.0 (+ ADX >= 17.5, ATR Band +0.25, Ext <= 3.5%, +DI > -DI)
Dataset: 2022-01-03 to 2026-11-30 (1,210 sessions)
================================================================================
"""

import sys
import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.stats import norm

BASE_DIR = Path("backtesting/banknifty_covered_call")
DATA_DIR = BASE_DIR / "data"
sys.path.append(str(BASE_DIR))

from final_independent_reconciler import (
    EmpiricalOptionDatabase,
    get_historical_lot_size,
    calculate_statutory_costs,
    find_call_strike,
    find_put_strike,
)

CAPITAL_BASE = 400000.0


def compute_adx_and_atr(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Computes Wilders ATR, +DI, -DI, and ADX."""
    data = df.copy()
    high = data["high"].values
    low = data["low"].values
    close = data["close"].values
    n = len(data)

    tr = np.zeros(n)
    tr[0] = high[0] - low[0]
    plus_dm = np.zeros(n)
    minus_dm = np.zeros(n)

    for i in range(1, n):
        h_diff = high[i] - high[i - 1]
        l_diff = low[i - 1] - low[i]
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))

        if h_diff > l_diff and h_diff > 0:
            plus_dm[i] = h_diff
        else:
            plus_dm[i] = 0.0

        if l_diff > h_diff and l_diff > 0:
            minus_dm[i] = l_diff
        else:
            minus_dm[i] = 0.0

    # Wilders smoothing (RMA)
    atr = np.zeros(n)
    smooth_pdm = np.zeros(n)
    smooth_mdm = np.zeros(n)

    atr[period - 1] = np.mean(tr[:period])
    smooth_pdm[period - 1] = np.mean(plus_dm[:period])
    smooth_mdm[period - 1] = np.mean(minus_dm[:period])

    for i in range(period, n):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
        smooth_pdm[i] = (smooth_pdm[i - 1] * (period - 1) + plus_dm[i]) / period
        smooth_mdm[i] = (smooth_mdm[i - 1] * (period - 1) + minus_dm[i]) / period

    plus_di = np.zeros(n)
    minus_di = np.zeros(n)
    dx = np.zeros(n)

    for i in range(period - 1, n):
        if atr[i] > 0:
            plus_di[i] = 100.0 * (smooth_pdm[i] / atr[i])
            minus_di[i] = 100.0 * (smooth_mdm[i] / atr[i])
        sum_di = plus_di[i] + minus_di[i]
        diff_di = abs(plus_di[i] - minus_di[i])
        dx[i] = (100.0 * diff_di / sum_di) if sum_di > 0 else 0.0

    adx = np.zeros(n)
    start_adx = 2 * period - 2
    if start_adx < n:
        adx[start_adx] = np.mean(dx[period - 1 : start_adx + 1])
        for i in range(start_adx + 1, n):
            adx[i] = (adx[i - 1] * (period - 1) + dx[i]) / period

    data["atr_14"] = atr
    data["plus_di"] = plus_di
    data["minus_di"] = minus_di
    data["adx_14"] = adx
    return data


def run_strategy_simulation(
    df_cont: pd.DataFrame,
    opt_db: EmpiricalOptionDatabase,
    name: str,
    ema_span: int = 40,
    call_delta: float = 0.20,
    put_delta: Optional[float] = 0.05,
    enable_rolling: bool = True,
    safe_roll_down: bool = True,
    max_m2m_loss_cap: Optional[float] = 30000.0,
    harvest_decay_pct: float = 0.75,
    min_entry_dte: int = 15,  # Aligned with production DEFAULT_MIN_ENTRY_DTE = 15
    max_entry_dte: int = 35,
    roll_dte: int = 10,
    enable_regime_filter: bool = False,
    adx_threshold: float = 17.5,
    atr_buffer_mult: float = 0.25,
    max_extension_pct: float = 3.5,
) -> Dict[str, Any]:
    data = compute_adx_and_atr(df_cont)
    ema_col = f"ema_{ema_span}"
    data[ema_col] = data["close"].ewm(span=ema_span, adjust=False).mean()

    fut_slip = 2.0
    opt_slip = 1.0
    opt_spread_penalty = 1.02

    campaigns = []
    daily_records = []
    in_camp = False
    pending_entry = False
    pending_exit = False
    pending_exit_reason = ""
    camp: Dict[str, Any] = {}
    cum_realized_pnl = 0.0

    warmup = max(100, ema_span + 20)

    for i in range(warmup, len(data)):
        curr_bar = data.iloc[i]
        date = curr_bar["trade_date"]
        open_px = curr_bar["open"]
        high_px = curr_bar["high"]
        low_px = curr_bar["low"]
        close_px = curr_bar["close"]
        prev_close = data.iloc[i - 1]["close"]
        trend_val = curr_bar[ema_col]
        dte = int(curr_bar["active_dte"])
        expiry = curr_bar["active_expiry"]
        contract_symbol = curr_bar.get("active_contract", f"BANKNIFTY-{expiry.strftime('%Y-%m-%d')}-FUT")
        applicable_lot = get_historical_lot_size(expiry)

        # -------------------------------------------------------------
        # STEP 1: Process Pending Orders at Market Open (Day T+1 Open)
        # -------------------------------------------------------------
        if in_camp and pending_exit:
            exit_spot = open_px
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], exit_spot, curr_dte, price_field="open")
            c_px *= opt_spread_penalty
            p_px = 0.0
            if camp["put_strike"]:
                p_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], exit_spot, curr_dte, price_field="open")
                p_px /= opt_spread_penalty

            fut_pnl = (exit_spot - camp["entry_spot"]) * camp["lot_size"]
            unrealized_c = (camp["call_entry_price"] - c_px) * camp["lot_size"]
            unrealized_p = (p_px - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
            gross_pnl = fut_pnl + camp["realized_opt_pnl"] + unrealized_c + unrealized_p

            camp["fut_turnover"] += exit_spot * camp["lot_size"]
            camp["fut_sell_turnover"] += exit_spot * camp["lot_size"]
            camp["opt_turnover"] += (c_px + p_px) * camp["lot_size"]
            camp["opt_buy_turnover"] += c_px * camp["lot_size"]
            camp["opt_sell_turnover"] += p_px * camp["lot_size"]

            costs = calculate_statutory_costs(
                num_orders=camp["orders"],
                fut_turnover=camp["fut_turnover"],
                opt_turnover=camp["opt_turnover"],
                fut_sell_turnover=camp["fut_sell_turnover"],
                opt_sell_turnover=camp["opt_sell_turnover"],
                opt_buy_turnover=camp["opt_buy_turnover"],
                fut_buy_turnover=camp["fut_buy_turnover"],
                lot_size=camp["lot_size"],
                fut_slip_pts=fut_slip,
                opt_slip_pts=opt_slip,
            )
            net_pnl = gross_pnl - costs["total_cost"]

            campaigns.append({
                "campaign_id": len(campaigns) + 1,
                "entry_date": camp["entry_date"],
                "exit_date": date,
                "holding_days": (date - camp["entry_date"]).days,
                "entry_spot": camp["entry_spot"],
                "exit_spot": exit_spot,
                "lot_size": camp["lot_size"],
                "fut_pnl": fut_pnl,
                "call_pnl": camp["realized_opt_pnl"] + unrealized_c,
                "put_pnl": unrealized_p,
                "gross_pnl": gross_pnl,
                "costs": costs["total_cost"],
                "net_pnl": net_pnl,
                "exit_reason": pending_exit_reason,
                "peak_m2m": camp["peak_net_m2m"],
                "trough_m2m": camp["trough_net_m2m"],
                "worst_gap": camp["worst_gap_loss"],
                "rolls_count": camp["roll_count"],
            })

            cum_realized_pnl += net_pnl
            in_camp = False
            pending_exit = False
            pending_exit_reason = ""

        elif not in_camp and pending_entry:
            entry_spot = open_px
            c_strike = find_call_strike(entry_spot, dte, delta=call_delta)
            p_strike = find_put_strike(entry_spot, dte, delta=put_delta) if put_delta else None
            c_px, _, _, _ = opt_db.get_quote(date, expiry, "CE", c_strike, entry_spot, dte, price_field="open")
            c_px /= opt_spread_penalty
            p_px = 0.0
            if p_strike:
                p_px, _, _, _ = opt_db.get_quote(date, expiry, "PE", p_strike, entry_spot, dte, price_field="open")
                p_px *= opt_spread_penalty

            entry_lot = applicable_lot
            camp = {
                "entry_date": date,
                "expiry_date": expiry,
                "contract_symbol": contract_symbol,
                "lot_size": entry_lot,
                "entry_spot": entry_spot,
                "entry_dte": dte,
                "call_strike": c_strike,
                "call_entry_price": c_px,
                "put_strike": p_strike,
                "put_entry_price": p_px,
                "realized_opt_pnl": 0.0,
                "roll_count": 0,
                "orders": 2 + (2 if put_delta else 0),
                "fut_turnover": entry_spot * entry_lot,
                "fut_buy_turnover": entry_spot * entry_lot,
                "fut_sell_turnover": 0.0,
                "opt_turnover": (c_px + p_px) * entry_lot,
                "opt_sell_turnover": c_px * entry_lot,
                "opt_buy_turnover": p_px * entry_lot,
                "peak_net_m2m": 0.0,
                "trough_net_m2m": 0.0,
                "worst_gap_loss": 0.0,
            }
            in_camp = True
            pending_entry = False

        # -------------------------------------------------------------
        # STEP 2: Mark-to-Market Tracking
        # -------------------------------------------------------------
        if in_camp:
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")
            p_close = 0.0
            if camp["put_strike"]:
                p_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], close_px, curr_dte, price_field="close")

            fut_m2m = (close_px - camp["entry_spot"]) * camp["lot_size"]
            call_m2m = (camp["call_entry_price"] - c_close) * camp["lot_size"]
            put_m2m = (p_close - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
            daily_net_m2m = fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m

            gap_fut = (open_px - prev_close) * camp["lot_size"]
            camp["worst_gap_loss"] = min(camp["worst_gap_loss"], gap_fut)

            low_fut_m2m = (low_px - camp["entry_spot"]) * camp["lot_size"]
            high_fut_m2m = (high_px - camp["entry_spot"]) * camp["lot_size"]
            intraday_trough = low_fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m
            intraday_peak = high_fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m

            camp["peak_net_m2m"] = max(camp["peak_net_m2m"], daily_net_m2m, intraday_peak)
            camp["trough_net_m2m"] = min(camp["trough_net_m2m"], daily_net_m2m, intraday_trough)

            daily_records.append({"trade_date": date, "equity": cum_realized_pnl + daily_net_m2m})
        else:
            daily_records.append({"trade_date": date, "equity": cum_realized_pnl})

        # -------------------------------------------------------------
        # STEP 3: Signal Evaluation at Candle Close
        # -------------------------------------------------------------
        if not in_camp and not pending_entry:
            trend_ok = close_px > trend_val
            dte_ok = min_entry_dte <= dte <= max_entry_dte

            if enable_regime_filter:
                # 1. Directional Dominance
                dmi_ok = curr_bar["plus_di"] > curr_bar["minus_di"]

                # 2. ADX Trend Strength
                adx_val = curr_bar["adx_14"]
                adx_slope_3d = adx_val - data.iloc[i - 3]["adx_14"] if i >= 3 else 0.0
                adx_ok = (adx_val >= adx_threshold) or (adx_val >= 15.0 and adx_slope_3d > 0)

                # 3. ATR Noise Band Buffer
                atr_band = trend_val + (atr_buffer_mult * curr_bar["atr_14"])
                atr_ok = close_px >= atr_band

                # 4. Parabolic Overextension Cap
                ext_pct = ((close_px - trend_val) / trend_val) * 100.0
                ext_ok = ext_pct <= max_extension_pct

                if trend_ok and dte_ok and dmi_ok and adx_ok and atr_ok and ext_ok:
                    pending_entry = True
            else:
                if trend_ok and dte_ok:
                    pending_entry = True

        elif in_camp and not pending_exit:
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")

            # Condition 1: Hard Net MTM Loss Cap
            if max_m2m_loss_cap and daily_net_m2m <= -max_m2m_loss_cap:
                pending_exit = True
                pending_exit_reason = f"MAX_MTM_CAP_BREACH (-₹{max_m2m_loss_cap:,.0f})"

            # Condition 2: Trend Filter Breakdown
            elif close_px < trend_val:
                pending_exit = True
                pending_exit_reason = "TREND_FILTER_BREAK"

            # Condition 3: Expiry Roll
            elif curr_dte <= roll_dte:
                pending_exit = True
                pending_exit_reason = "EXPIRY_ROLL"

            # Condition 4: Dynamic Intra-Cycle Rolling
            elif enable_rolling and curr_dte >= 15:
                decay_pct = (camp["call_entry_price"] - c_close) / camp["call_entry_price"] if camp["call_entry_price"] > 0 else 0.0
                is_rally_defense = c_close >= (3.0 * camp["call_entry_price"]) and (camp["call_entry_price"] > 0)
                is_decay_harvest = decay_pct >= harvest_decay_pct

                if is_decay_harvest or is_rally_defense:
                    new_call_strike = find_call_strike(close_px, curr_dte, delta=call_delta)
                    is_safe_roll = True
                    if safe_roll_down and new_call_strike < camp["call_strike"]:
                        # Option A Safe Roll-Down: Enforce strike floor >= futures entry price
                        if new_call_strike < camp["entry_spot"]:
                            is_safe_roll = False

                    if new_call_strike != camp["call_strike"] and is_safe_roll:
                        realized_close_leg = (camp["call_entry_price"] - c_close) * camp["lot_size"]
                        new_c_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", new_call_strike, close_px, curr_dte, price_field="close")
                        new_c_px /= opt_spread_penalty

                        roll_orders = 2
                        roll_turnover = (c_close + new_c_px) * camp["lot_size"]
                        roll_costs = calculate_statutory_costs(
                            num_orders=roll_orders,
                            fut_turnover=0.0,
                            opt_turnover=roll_turnover,
                            fut_sell_turnover=0.0,
                            opt_sell_turnover=new_c_px * camp["lot_size"],
                            opt_buy_turnover=c_close * camp["lot_size"],
                            fut_buy_turnover=0.0,
                            lot_size=camp["lot_size"],
                            fut_slip_pts=0.0,
                            opt_slip_pts=opt_slip,
                        )

                        camp["realized_opt_pnl"] += realized_close_leg - roll_costs["total_cost"]
                        camp["call_strike"] = new_call_strike
                        camp["call_entry_price"] = new_c_px
                        camp["roll_count"] += 1
                        camp["orders"] += roll_orders
                        camp["opt_turnover"] += roll_turnover
                        camp["opt_buy_turnover"] += c_close * camp["lot_size"]
                        camp["opt_sell_turnover"] += new_c_px * camp["lot_size"]

    # Post-process metrics
    df_camps = pd.DataFrame(campaigns)
    df_daily = pd.DataFrame(daily_records)

    total_camps = len(df_camps)
    win_camps = len(df_camps[df_camps["net_pnl"] > 0])
    loss_camps = len(df_camps[df_camps["net_pnl"] < 0])
    win_rate = (win_camps / total_camps * 100.0) if total_camps > 0 else 0.0

    total_net_pnl = float(df_camps["net_pnl"].sum())
    gross_profit = float(df_camps[df_camps["net_pnl"] > 0]["net_pnl"].sum())
    gross_loss = abs(float(df_camps[df_camps["net_pnl"] < 0]["net_pnl"].sum()))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else np.nan

    roc_pct = (total_net_pnl / CAPITAL_BASE) * 100.0

    # Max Drawdown
    if len(df_daily) > 0:
        df_daily["peak"] = df_daily["equity"].cummax()
        df_daily["dd_inr"] = df_daily["peak"] - df_daily["equity"]
        df_daily["dd_pct"] = (df_daily["dd_inr"] / (CAPITAL_BASE + df_daily["peak"].clip(lower=0))) * 100.0
        max_m2m_dd_inr = float(df_daily["dd_inr"].max())
        max_m2m_dd_pct = float(df_daily["dd_pct"].max())
    else:
        max_m2m_dd_inr = 0.0
        max_m2m_dd_pct = 0.0

    worst_mae = float(df_camps["trough_m2m"].min()) if len(df_camps) > 0 else 0.0
    worst_gap = float(df_camps["worst_gap"].min()) if len(df_camps) > 0 else 0.0
    total_rolls = int(df_camps["rolls_count"].sum()) if len(df_camps) > 0 else 0
    total_costs = float(df_camps["costs"].sum()) if len(df_camps) > 0 else 0.0

    calmar = (total_net_pnl / max_m2m_dd_inr) if max_m2m_dd_inr > 0 else 0.0

    fut_contrib = float(df_camps["fut_pnl"].sum()) if len(df_camps) > 0 else 0.0
    call_contrib = float(df_camps["call_pnl"].sum()) if len(df_camps) > 0 else 0.0
    put_contrib = float(df_camps["put_pnl"].sum()) if len(df_camps) > 0 else 0.0

    return {
        "name": name,
        "total_campaigns": total_camps,
        "wins": win_camps,
        "losses": loss_camps,
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "total_net_pnl": total_net_pnl,
        "roc_pct": roc_pct,
        "max_m2m_dd_inr": max_m2m_dd_inr,
        "max_m2m_dd_pct": max_m2m_dd_pct,
        "worst_mae": worst_mae,
        "worst_gap": worst_gap,
        "calmar": calmar,
        "total_costs": total_costs,
        "total_rolls": total_rolls,
        "fut_pnl": fut_contrib,
        "call_pnl": call_contrib,
        "put_pnl": put_contrib,
        "df_camps": df_camps,
        "df_daily": df_daily,
    }


def main():
    print("=" * 85)
    print("BANKNIFTY BACKTEST REPORT: REGIME-CONFIRMED (V2.2.0) VS BASELINE (V2.1.0)")
    print("=" * 85)

    opt_db_path = DATA_DIR / "banknifty_options_historical.parquet"
    print(f"[*] Loading empirical options database from {opt_db_path}...")
    t0 = time.time()
    opt_db = EmpiricalOptionDatabase(opt_db_path)
    print(f"[+] Loaded empirical option quotes in {time.time() - t0:.2f}s.")

    cont_path = Path("backtesting/oi/data/normalized/BANKNIFTY_continuous.parquet")
    if not cont_path.exists():
        cont_path = Path("research/oi/normalized/BANKNIFTY_continuous.parquet")
    df_cont = pd.read_parquet(cont_path)
    print(f"[*] Continuous Futures: {len(df_cont):,} sessions ({df_cont['trade_date'].min()} to {df_cont['trade_date'].max()})")

    # 1. Simulate Baseline V2.1.0
    print("\n[1/2] Simulating Established Baseline V2.1.0 (No Regime Filter)...")
    res_base = run_strategy_simulation(
        df_cont, opt_db, name="Baseline V2.1.0",
        ema_span=40, call_delta=0.20, put_delta=0.05,
        enable_rolling=True, safe_roll_down=True, max_m2m_loss_cap=30000.0,
        enable_regime_filter=False
    )

    # 2. Simulate Regime-Confirmed V2.2.0
    print("[2/2] Simulating Regime-Confirmed V2.2.0 (ADX >= 17.5, ATR Band +0.25, Ext <= 3.5%)...")
    res_regime = run_strategy_simulation(
        df_cont, opt_db, name="Regime-Confirmed V2.2.0",
        ema_span=40, call_delta=0.20, put_delta=0.05,
        enable_rolling=True, safe_roll_down=True, max_m2m_loss_cap=30000.0,
        enable_regime_filter=True, adx_threshold=17.5, atr_buffer_mult=0.25, max_extension_pct=3.5
    )

    # Print Scorecard
    print("\n" + "=" * 85)
    print("EXECUTIVE PERFORMANCE COMPARISON SCORECARD (2022 - 2026)")
    print("=" * 85)
    metrics_table = [
        ("Architecture", "Baseline V2.1.0", "Regime-Confirmed V2.2.0", "Advantage"),
        ("Regime Confirmation", "Disabled (Spot >= 40-EMA)", "ADX >= 17.5 + ATR Buffer", "Eliminates sideways churn"),
        ("Overextension Cap", "None (Uncapped)", "Max +3.5% above EMA40", "Prevents buying tops"),
        ("Total Realized Net P&L", f"₹{res_base['total_net_pnl']:,.2f}", f"₹{res_regime['total_net_pnl']:,.2f}", f"+₹{res_regime['total_net_pnl'] - res_base['total_net_pnl']:,.2f} (+{(res_regime['total_net_pnl']/res_base['total_net_pnl'] - 1)*100:.1f}%)"),
        ("Return on ₹4L Capital", f"{res_base['roc_pct']:.2f}%", f"{res_regime['roc_pct']:.2f}%", f"+{res_regime['roc_pct'] - res_base['roc_pct']:.2f}% RoC"),
        ("Total Campaigns", f"{res_base['total_campaigns']} (Wins: {res_base['wins']}, Losses: {res_base['losses']})", f"{res_regime['total_campaigns']} (Wins: {res_regime['wins']}, Losses: {res_regime['losses']})", f"{res_base['losses'] - res_regime['losses']} fewer losing campaigns"),
        ("Win Rate (%)", f"{res_base['win_rate_pct']:.2f}%", f"{res_regime['win_rate_pct']:.2f}%", f"+{res_regime['win_rate_pct'] - res_base['win_rate_pct']:.2f}% Win Rate"),
        ("Profit Factor", f"{res_base['profit_factor']:.2f}", f"{res_regime['profit_factor']:.2f}", f"+{res_regime['profit_factor'] - res_base['profit_factor']:.2f} Risk-Reward"),
        ("Max MTM Drawdown", f"₹{res_base['max_m2m_dd_inr']:,.2f} ({res_base['max_m2m_dd_pct']:.2f}%)", f"₹{res_regime['max_m2m_dd_inr']:,.2f} ({res_regime['max_m2m_dd_pct']:.2f}%)", f"₹{res_base['max_m2m_dd_inr'] - res_regime['max_m2m_dd_inr']:,.2f} DD reduction"),
        ("Worst Campaign MAE", f"₹{res_base['worst_mae']:,.2f}", f"₹{res_regime['worst_mae']:,.2f}", f"₹{res_regime['worst_mae'] - res_base['worst_mae']:,.2f} tail buffer"),
        ("Calmar Ratio", f"{res_base['calmar']:.2f}", f"{res_regime['calmar']:.2f}", f"+{res_regime['calmar'] - res_base['calmar']:.2f} Efficiency"),
        ("Intra-Cycle Rolls", f"{res_base['total_rolls']} rolls", f"{res_regime['total_rolls']} rolls", "Safe Option A harvesting"),
    ]

    for m, b, u, d in metrics_table:
        print(f"{m:>28}: {b:>26} | {u:>26} | {d}")

    # Yearly Breakdown
    print("\n" + "=" * 85)
    print("YEAR-BY-YEAR NET P&L COMPARISON (₹)")
    print("=" * 85)

    df_b = res_base["df_camps"].copy()
    df_b["year"] = pd.to_datetime(df_b["entry_date"]).dt.year
    yb = df_b.groupby("year")["net_pnl"].agg(PnL="sum", Wins=lambda x: (x > 0).sum(), Losses=lambda x: (x < 0).sum())

    df_r = res_regime["df_camps"].copy()
    df_r["year"] = pd.to_datetime(df_r["entry_date"]).dt.year
    yr = df_r.groupby("year")["net_pnl"].agg(PnL="sum", Wins=lambda x: (x > 0).sum(), Losses=lambda x: (x < 0).sum())

    years = sorted(list(set(yb.index).union(set(yr.index))))
    print(f"{'Year':>6} | {'Baseline V2.1.0':>22} | {'Regime-Confirmed V2.2.0':>24} | {'Net Advantage':>18}")
    print("-" * 85)
    for y in years:
        b_pnl = yb.loc[y, "PnL"] if y in yb.index else 0.0
        b_w = yb.loc[y, "Wins"] if y in yb.index else 0
        b_l = yb.loc[y, "Losses"] if y in yb.index else 0

        r_pnl = yr.loc[y, "PnL"] if y in yr.index else 0.0
        r_w = yr.loc[y, "Wins"] if y in yr.index else 0
        r_l = yr.loc[y, "Losses"] if y in yr.index else 0

        adv = r_pnl - b_pnl
        adv_str = f"+₹{adv:,.2f}" if adv >= 0 else f"-₹{abs(adv):,.2f}"
        print(f"{y:>6} | ₹{b_pnl:>11,.2f} ({b_w}W/{b_l}L) | ₹{r_pnl:>12,.2f} ({r_w}W/{r_l}L) | {adv_str:>18}")

    print("-" * 85)
    tot_b = res_base["total_net_pnl"]
    tot_r = res_regime["total_net_pnl"]
    tot_adv = tot_r - tot_b
    print(f"{'TOTAL':>6} | ₹{tot_b:>11,.2f} ({res_base['wins']}W/{res_base['losses']}L) | ₹{tot_r:>12,.2f} ({res_regime['wins']}W/{res_regime['losses']}L) | {f'+₹{tot_adv:,.2f}':>18}")
    print("=" * 85)


if __name__ == "__main__":
    main()
