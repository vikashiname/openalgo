#!/usr/bin/env python3
"""
================================================================================
BANKNIFTY PHASE 2 QUANT RESEARCH: DYNAMIC VIX/IV-RANK CALL DELTA & EVENT-CRUSH
Location: backtesting/banknifty_covered_call/research_phase2_vix_and_events.py
================================================================================
Console-only research & ablation script (zero production code modifications).
Tests Quant Council Phase 2 proposals (within CRO risk bounds):
  - Dynamic VIX Level Call Delta: VIX<13 -> 0.25, 13-20 -> 0.20, VIX>20 -> 0.15
  - Dynamic VIX Percentile (252d causal IV Rank): <25 -> 0.25, 25-75 -> 0.20, >75 -> 0.15
  - Inverted VIX sanity check: VIX<13 -> 0.15, VIX>20 -> 0.25
  - VIX-Scaled sigma strike selection ablation (using live causal VIX as sigma)
  - RBI MPC + Union Budget Event-Crush Rules (2022-2026 scheduled dates only;
    excludes surprise May 4, 2022 emergency hike for zero look-ahead):
      * Freeze intra-cycle call rolling 1 trading day pre-event
      * Compress decay harvest threshold 75% -> 55% for 3 trading days post-event
      * Ablation: also test pausing new entries 1 trading day pre-event
Walk-forward chronological split:
  DEV: 2022-2023 | VAL: 2024 | OOS: 2025-2026-12-23
================================================================================
"""

import sys
import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

import numpy as np
import pandas as pd

BASE_DIR = Path("backtesting/banknifty_covered_call")
DATA_DIR = BASE_DIR / "data"
sys.path.insert(0, str(BASE_DIR))

from final_independent_reconciler import (
    EmpiricalOptionDatabase,
    get_historical_lot_size,
    calculate_statutory_costs,
    find_call_strike,
    find_put_strike,
)
from simulate_regime_confirmed_collar import compute_adx_and_atr

CAPITAL_BASE = 400000.0

# Scheduled RBI MPC announcement dates (2022-2026).
# Excludes unscheduled May 4, 2022 emergency hike (cannot be known 24h in advance).
RBI_MPC_DATES = [
    # 2022
    "2022-02-10", "2022-04-08", "2022-06-08", "2022-08-05", "2022-09-30", "2022-12-07",
    # 2023
    "2023-02-08", "2023-04-06", "2023-06-08", "2023-08-10", "2023-10-06", "2023-12-08",
    # 2024
    "2024-02-08", "2024-04-05", "2024-06-07", "2024-08-08", "2024-10-09", "2024-12-06",
    # 2025
    "2025-02-07", "2025-04-09", "2025-06-06", "2025-08-06", "2025-10-01", "2025-12-05",
    # 2026
    "2026-02-05", "2026-04-08", "2026-06-05", "2026-08-05", "2026-10-07", "2026-12-04",
]

# Scheduled Union Budget presentation dates (2022-2026).
UNION_BUDGET_DATES = [
    "2022-02-01",
    "2023-02-01",
    "2024-02-01",
    "2024-07-23",
    "2025-02-01",
    "2026-02-01",
]

ALL_SCHEDULED_EVENTS = sorted(pd.to_datetime(list(set(RBI_MPC_DATES + UNION_BUDGET_DATES))))


def build_event_flags(trading_dates: pd.Series) -> pd.DataFrame:
    """
    Maps scheduled event dates onto trading calendar with zero look-ahead:
      - is_pre_event: 1 trading day immediately before event (or event day before announcement)
      - is_post_event: event day itself + next 2 trading days (3-session post-event crush window)
    """
    dts = pd.to_datetime(trading_dates).sort_values().reset_index(drop=True)
    dt_list = list(dts)
    pre_event = np.zeros(len(dt_list), dtype=bool)
    post_event = np.zeros(len(dt_list), dtype=bool)

    for ev in ALL_SCHEDULED_EVENTS:
        # First trading session on or after event date
        idx = int(np.searchsorted(dt_list, ev, side="left"))
        if idx >= len(dt_list):
            continue
        # 1 trading session immediately prior to event
        if idx - 1 >= 0:
            pre_event[idx - 1] = True
        # 3 trading sessions starting on/after event date (IV crush window)
        for j in range(idx, min(idx + 3, len(dt_list))):
            post_event[j] = True

    return pd.DataFrame({
        "trade_date": dts,
        "is_pre_event": pre_event,
        "is_post_event": post_event,
    })


def attach_vix_and_events(df_cont: pd.DataFrame, vix_path: Path) -> pd.DataFrame:
    """Attaches causal India VIX close, 252d rolling percentile rank, and event flags."""
    df = df_cont.copy()
    vix = pd.read_parquet(vix_path).copy()
    vix["trade_date"] = pd.to_datetime(vix["Date"]).dt.normalize()
    vix = vix.sort_values("trade_date")[["trade_date", "Close"]].rename(columns={"Close": "vix_close"})

    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.normalize()
    df = df.merge(vix, on="trade_date", how="left")
    # Causal forward-fill only (no backfill!)
    df["vix_close"] = df["vix_close"].ffill()

    # Causal 252-day rolling percentile rank (uses history up to and including day t)
    def _pct_rank_last(arr: np.ndarray) -> float:
        valid = arr[~np.isnan(arr)]
        if len(valid) < 20:
            return np.nan
        return float((valid <= valid[-1]).mean() * 100.0)

    df["vix_pct_252"] = df["vix_close"].rolling(window=252, min_periods=60).apply(_pct_rank_last, raw=True)

    # Also compute full causal history using pre-2022 VIX data for early 2022 warm rank
    vix_full = vix.copy()
    vix_full["vix_pct_252_full"] = vix_full["vix_close"].rolling(window=252, min_periods=60).apply(_pct_rank_last, raw=True)
    df = df.merge(vix_full[["trade_date", "vix_pct_252_full"]], on="trade_date", how="left")
    df["vix_pct_252"] = df["vix_pct_252_full"].ffill()
    df.drop(columns=["vix_pct_252_full"], inplace=True)

    ev_df = build_event_flags(df["trade_date"])
    df = df.merge(ev_df, on="trade_date", how="left")
    return df


def select_call_delta(mode: str, vix: float, vix_pct: float, base_delta: float = 0.20) -> float:
    """Selects call delta strictly bounded within CRO mandate [0.15, 0.30]."""
    if mode == "fixed" or np.isnan(vix):
        return base_delta
    elif mode == "vix_level":
        if vix < 13.0:
            return 0.25
        elif vix > 20.0:
            return 0.15
        return 0.20
    elif mode == "vix_rank":
        if np.isnan(vix_pct):
            return base_delta
        if vix_pct < 25.0:
            return 0.25
        elif vix_pct > 75.0:
            return 0.15
        return 0.20
    elif mode == "vix_inverted":
        # Anti-overfitting sanity check: flip the hypothesis
        if vix < 13.0:
            return 0.15
        elif vix > 20.0:
            return 0.25
        return 0.20
    raise ValueError(f"Unknown delta mode: {mode}")


def run_phase2_sim(
    df_enriched: pd.DataFrame,
    opt_db: EmpiricalOptionDatabase,
    name: str,
    enable_regime_filter: bool = True,
    delta_mode: str = "fixed",
    use_vix_sigma: bool = False,
    enable_event_roll_rules: bool = False,
    enable_event_entry_pause: bool = False,
    ema_span: int = 40,
    base_call_delta: float = 0.20,
    put_delta: float = 0.05,
    max_m2m_loss_cap: float = 30000.0,
    harvest_decay_pct: float = 0.75,
    post_event_harvest_pct: float = 0.55,
    min_entry_dte: int = 20,
    max_entry_dte: int = 35,
    roll_dte: int = 10,
    adx_threshold: float = 17.5,
    atr_buffer_mult: float = 0.25,
    max_extension_pct: float = 3.5,
) -> Dict[str, Any]:
    data = compute_adx_and_atr(df_enriched)
    ema_col = f"ema_{ema_span}"
    data[ema_col] = data["close"].ewm(span=ema_span, adjust=False).mean()

    fut_slip = 2.0
    opt_slip = 1.0
    opt_spread_penalty = 1.02

    campaigns = []
    daily_records = []
    in_camp = False
    pending_entry = False
    pending_entry_delta = base_call_delta
    pending_entry_vix = np.nan
    pending_entry_sigma = 0.18
    pending_exit = False
    pending_exit_reason = ""
    camp: Dict[str, Any] = {}
    cum_realized_pnl = 0.0
    pre_event_frozen_rolls = 0
    post_event_triggered_rolls = 0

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
        applicable_lot = get_historical_lot_size(expiry)
        vix_val = float(curr_bar["vix_close"]) if pd.notna(curr_bar["vix_close"]) else np.nan
        vix_pct = float(curr_bar["vix_pct_252"]) if pd.notna(curr_bar["vix_pct_252"]) else np.nan
        is_pre_event = bool(curr_bar["is_pre_event"])
        is_post_event = bool(curr_bar["is_post_event"])
        eff_sigma = max(0.08, min(0.50, vix_val / 100.0)) if (use_vix_sigma and pd.notna(vix_val)) else 0.18

        # STEP 1: Process Pending Orders at Day T Open
        if in_camp and pending_exit:
            exit_spot = open_px
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], exit_spot, curr_dte, price_field="open")
            c_px *= opt_spread_penalty
            p_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], exit_spot, curr_dte, price_field="open")
            p_px /= opt_spread_penalty

            fut_pnl = (exit_spot - camp["entry_spot"]) * camp["lot_size"]
            unrealized_c = (camp["call_entry_price"] - c_px) * camp["lot_size"]
            unrealized_p = (p_px - camp["put_entry_price"]) * camp["lot_size"]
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
                "entry_vix": camp["entry_vix"],
                "entry_call_delta": camp["entry_call_delta"],
                "call_strike": camp["init_call_strike"],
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
                "trough_m2m": camp["trough_net_m2m"],
                "rolls_count": camp["roll_count"],
            })

            cum_realized_pnl += net_pnl
            in_camp = False
            pending_exit = False
            pending_exit_reason = ""

        elif not in_camp and pending_entry:
            entry_spot = open_px
            c_strike = find_call_strike(entry_spot, dte, delta=pending_entry_delta, sigma=pending_entry_sigma)
            p_strike = find_put_strike(entry_spot, dte, delta=put_delta, sigma=0.18)
            c_px, _, _, _ = opt_db.get_quote(date, expiry, "CE", c_strike, entry_spot, dte, price_field="open")
            c_px /= opt_spread_penalty
            p_px, _, _, _ = opt_db.get_quote(date, expiry, "PE", p_strike, entry_spot, dte, price_field="open")
            p_px *= opt_spread_penalty

            entry_lot = applicable_lot
            camp = {
                "entry_date": date,
                "expiry_date": expiry,
                "lot_size": entry_lot,
                "entry_spot": entry_spot,
                "entry_vix": pending_entry_vix,
                "entry_call_delta": pending_entry_delta,
                "init_call_strike": c_strike,
                "call_strike": c_strike,
                "call_entry_price": c_px,
                "put_strike": p_strike,
                "put_entry_price": p_px,
                "realized_opt_pnl": 0.0,
                "roll_count": 0,
                "orders": 4,
                "fut_turnover": entry_spot * entry_lot,
                "fut_buy_turnover": entry_spot * entry_lot,
                "fut_sell_turnover": 0.0,
                "opt_turnover": (c_px + p_px) * entry_lot,
                "opt_sell_turnover": c_px * entry_lot,
                "opt_buy_turnover": p_px * entry_lot,
                "peak_net_m2m": 0.0,
                "trough_net_m2m": 0.0,
            }
            in_camp = True
            pending_entry = False

        # STEP 2: Mark-to-Market
        if in_camp:
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")
            p_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], close_px, curr_dte, price_field="close")

            fut_m2m = (close_px - camp["entry_spot"]) * camp["lot_size"]
            call_m2m = (camp["call_entry_price"] - c_close) * camp["lot_size"]
            put_m2m = (p_close - camp["put_entry_price"]) * camp["lot_size"]
            daily_net_m2m = fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m

            low_fut_m2m = (low_px - camp["entry_spot"]) * camp["lot_size"]
            intraday_trough = low_fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m
            camp["trough_net_m2m"] = min(camp["trough_net_m2m"], daily_net_m2m, intraday_trough)

            daily_records.append({"trade_date": date, "equity": cum_realized_pnl + daily_net_m2m})
        else:
            daily_records.append({"trade_date": date, "equity": cum_realized_pnl})

        # STEP 3: Signal Evaluation at Close
        if not in_camp and not pending_entry:
            trend_ok = close_px > trend_val
            dte_ok = min_entry_dte <= dte <= max_entry_dte
            event_ok = not (enable_event_entry_pause and is_pre_event)

            if enable_regime_filter:
                dmi_ok = curr_bar["plus_di"] > curr_bar["minus_di"]
                adx_val = curr_bar["adx_14"]
                adx_slope_3d = adx_val - data.iloc[i - 3]["adx_14"] if i >= 3 else 0.0
                adx_ok = (adx_val >= adx_threshold) or (adx_val >= 15.0 and adx_slope_3d > 0)
                atr_band = trend_val + (atr_buffer_mult * curr_bar["atr_14"])
                atr_ok = close_px >= atr_band
                ext_pct = ((close_px - trend_val) / trend_val) * 100.0
                ext_ok = ext_pct <= max_extension_pct
                enter = trend_ok and dte_ok and dmi_ok and adx_ok and atr_ok and ext_ok and event_ok
            else:
                enter = trend_ok and dte_ok and event_ok

            if enter:
                pending_entry = True
                pending_entry_delta = select_call_delta(delta_mode, vix_val, vix_pct, base_call_delta)
                pending_entry_vix = vix_val
                pending_entry_sigma = eff_sigma

        elif in_camp and not pending_exit:
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")

            if max_m2m_loss_cap and daily_net_m2m <= -max_m2m_loss_cap:
                pending_exit = True
                pending_exit_reason = f"MAX_MTM_CAP_BREACH (-₹{max_m2m_loss_cap:,.0f})"
            elif close_px < trend_val:
                pending_exit = True
                pending_exit_reason = "TREND_FILTER_BREAK"
            elif curr_dte <= roll_dte:
                pending_exit = True
                pending_exit_reason = "EXPIRY_ROLL"
            elif curr_dte >= 15:
                decay_pct = (camp["call_entry_price"] - c_close) / camp["call_entry_price"] if camp["call_entry_price"] > 0 else 0.0
                is_rally_defense = c_close >= (3.0 * camp["call_entry_price"]) and (camp["call_entry_price"] > 0)
                eff_harvest = post_event_harvest_pct if (enable_event_roll_rules and is_post_event) else harvest_decay_pct
                is_decay_harvest = decay_pct >= eff_harvest

                if is_decay_harvest or is_rally_defense:
                    if enable_event_roll_rules and is_pre_event:
                        pre_event_frozen_rolls += 1
                    else:
                        roll_delta = select_call_delta(delta_mode, vix_val, vix_pct, base_call_delta)
                        new_call_strike = find_call_strike(close_px, curr_dte, delta=roll_delta, sigma=eff_sigma)
                        is_safe_roll = True
                        if new_call_strike < camp["call_strike"] and new_call_strike < camp["entry_spot"]:
                            is_safe_roll = False

                        if new_call_strike != camp["call_strike"] and is_safe_roll:
                            if enable_event_roll_rules and is_post_event and (harvest_decay_pct > decay_pct >= post_event_harvest_pct):
                                post_event_triggered_rolls += 1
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

    df_c = pd.DataFrame(campaigns)
    df_d = pd.DataFrame(daily_records)

    total_pnl = float(df_c["net_pnl"].sum())
    wins = int((df_c["net_pnl"] > 0).sum())
    losses = int((df_c["net_pnl"] < 0).sum())
    n = len(df_c)
    wr = wins / n * 100.0 if n else 0.0
    gp = float(df_c[df_c["net_pnl"] > 0]["net_pnl"].sum())
    gl = abs(float(df_c[df_c["net_pnl"] < 0]["net_pnl"].sum()))
    pf = gp / gl if gl > 0 else np.nan

    df_d["peak"] = df_d["equity"].cummax()
    df_d["dd_inr"] = df_d["peak"] - df_d["equity"]
    df_d["dd_pct"] = (df_d["dd_inr"] / (CAPITAL_BASE + df_d["peak"].clip(lower=0))) * 100.0
    max_dd = float(df_d["dd_inr"].max())
    max_dd_pct = float(df_d["dd_pct"].max())
    calmar = total_pnl / max_dd if max_dd > 0 else 0.0

    # Chronological splits by entry year
    yr = pd.to_datetime(df_c["entry_date"]).dt.year
    dev_pnl = float(df_c[yr <= 2023]["net_pnl"].sum())
    val_pnl = float(df_c[yr == 2024]["net_pnl"].sum())
    oos_pnl = float(df_c[yr >= 2025]["net_pnl"].sum())

    return {
        "name": name,
        "campaigns": n,
        "wins": wins,
        "losses": losses,
        "win_rate": wr,
        "pf": pf,
        "net_pnl": total_pnl,
        "roc_pct": total_pnl / CAPITAL_BASE * 100.0,
        "max_dd": max_dd,
        "max_dd_pct": max_dd_pct,
        "calmar": calmar,
        "rolls": int(df_c["rolls_count"].sum()),
        "frozen_rolls": pre_event_frozen_rolls,
        "post_ev_rolls": post_event_triggered_rolls,
        "dev_pnl": dev_pnl,
        "val_pnl": val_pnl,
        "oos_pnl": oos_pnl,
        "df_camps": df_c,
    }


def print_table(title: str, results: List[Dict[str, Any]], base_pnl: float):
    print("\n" + "=" * 124)
    print(title)
    print("=" * 124)
    hdr = (
        f"{'Variant':<34} | {'N':>2} | {'WR%':>5} | {'PF':>4} | {'Net P&L':>12} | {'Δ vs Base':>11} | "
        f"{'MaxDD':>10} | {'Cal':>4} | {'Rolls':>5} | {'DEV 22-23':>10} | {'VAL 24':>9} | {'OOS 25-26':>10}"
    )
    print(hdr)
    print("-" * 124)
    for r in results:
        diff = r["net_pnl"] - base_pnl
        diff_s = f"{diff:+,.0f}"
        print(
            f"{r['name']:<34} | {r['campaigns']:>2} | {r['win_rate']:>5.1f} | {r['pf']:>4.2f} | "
            f"₹{r['net_pnl']:>10,.0f} | ₹{diff_s:>9} | ₹{r['max_dd']:>8,.0f} | {r['calmar']:>4.2f} | "
            f"{r['rolls']:>5} | ₹{r['dev_pnl']:>8,.0f} | ₹{r['val_pnl']:>7,.0f} | ₹{r['oos_pnl']:>8,.0f}"
        )
    print("=" * 124)


def print_campaign_diff(base_r: Dict[str, Any], test_r: Dict[str, Any], label: str):
    cb = base_r["df_camps"][["entry_date", "exit_date", "entry_vix", "call_strike", "rolls_count", "net_pnl"]].copy()
    ct = test_r["df_camps"][["entry_date", "entry_vix", "entry_call_delta", "call_strike", "rolls_count", "net_pnl"]].copy()
    m = cb.merge(ct, on="entry_date", suffixes=("_base", "_p2"), how="outer")
    m["diff"] = m["net_pnl_p2"].fillna(0) - m["net_pnl_base"].fillna(0)
    changed = m[m["diff"].abs() > 1.0].copy()
    print(f"\n--- Campaign-level diffs: {label} ({len(changed)} campaigns changed) ---")
    if changed.empty:
        print("  (Zero campaigns changed!)")
        return
    for _, row in changed.iterrows():
        dt = pd.to_datetime(row["entry_date"]).strftime("%Y-%m-%d")
        print(
            f"  {dt} | VIX={row['entry_vix_p2']:5.2f} | Δ={row['entry_call_delta']:.2f} | "
            f"K: {row['call_strike_base']:.0f}->{row['call_strike_p2']:.0f} | "
            f"Rolls: {row['rolls_count_base']:.0f}->{row['rolls_count_p2']:.0f} | "
            f"Base: ₹{row['net_pnl_base']:>9,.0f} -> P2: ₹{row['net_pnl_p2']:>9,.0f} | "
            f"Diff: {row['diff']:>+9,.0f}"
        )
    print(f"  Event hooks: frozen pre-event rolls={test_r['frozen_rolls']}, post-event accelerated rolls={test_r['post_ev_rolls']}")


def main():
    opt_db = EmpiricalOptionDatabase(DATA_DIR / "banknifty_options_historical.parquet")
    df_cont = pd.read_parquet(Path("backtesting/oi/data/normalized/BANKNIFTY_continuous.parquet"))
    df_enr = attach_vix_and_events(df_cont, DATA_DIR / "india_vix_historical.parquet")
    print(f"[*] Enriched dataset: {len(df_enr)} rows ({df_enr['trade_date'].min().date()} -> {df_enr['trade_date'].max().date()})")
    print(f"[*] Scheduled macro events mapped: {len(ALL_SCHEDULED_EVENTS)} (RBI MPC + Union Budget, excl. surprise May 4 2022)")
    print(f"[*] Pre-event trading days: {df_enr['is_pre_event'].sum()}, Post-event crush days: {df_enr['is_post_event'].sum()}")

    specs = [
        ("Base (0.20 CE, 75% decay)", dict(delta_mode="fixed")),
        ("P2-A: VIX Level Delta", dict(delta_mode="vix_level")),
        ("P2-B: VIX Rank (252d) Delta", dict(delta_mode="vix_rank")),
        ("P2-C: VIX Inverted (sanity)", dict(delta_mode="vix_inverted")),
        ("P2-D: Event-Crush Rules", dict(delta_mode="fixed", enable_event_roll_rules=True)),
        ("P2-E: VIX Level + Event-Crush", dict(delta_mode="vix_level", enable_event_roll_rules=True)),
        ("P2-F: VIX Rank + Event-Crush", dict(delta_mode="vix_rank", enable_event_roll_rules=True)),
        ("P2-G: Base + Pre-Event Pause", dict(delta_mode="fixed", enable_event_entry_pause=True)),
        ("P2-H: Base w/ Live VIX Sigma", dict(delta_mode="fixed", use_vix_sigma=True)),
        ("P2-I: VIX Level w/ Live VIX Sigma", dict(delta_mode="vix_level", use_vix_sigma=True)),
    ]

    # 1. On V2.2.0 Regime-Confirmed
    res_v22 = [run_phase2_sim(df_enr, opt_db, nm, enable_regime_filter=True, **kw) for nm, kw in specs]
    print_table("PHASE 2 ABLATION ON V2.2.0 (REGIME-CONFIRMED DEFENSIVE COLLAR, 2022 - 2026-12-23)", res_v22, res_v22[0]["net_pnl"])

    # Detailed campaign diffs on V2.2.0
    for idx in [1, 2, 4, 7, 9]:
        print_campaign_diff(res_v22[0], res_v22[idx], specs[idx][0])

    # 2. Cross-check on V2.1.0 Unfiltered (larger sample size: 50 campaigns)
    res_v21 = [run_phase2_sim(df_enr, opt_db, nm, enable_regime_filter=False, **kw) for nm, kw in specs]
    print_table("ROBUSTNESS CHECK ON V2.1.0 (UNFILTERED 40-EMA, 50 CAMPAIGNS, 2022 - 2026-12-23)", res_v21, res_v21[0]["net_pnl"])


if __name__ == "__main__":
    main()
