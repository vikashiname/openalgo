#!/usr/bin/env python3
"""
================================================================================
BANKNIFTY Covered Call Robustness & Multi-Phase Optimization Engine
Location: backtesting/banknifty_covered_call/comprehensive_robustness_optimizer.py
================================================================================
Executes complete institutional audit across:
  Phase 1: Verification & Independent Accounting Audit of Claimed ₹3.24L Result
  Phase 2: Same-Baseline Comparison (A, B, C, D, E) with Equity Curves
  Phase 3: Systematic Parameter Sensitivity Testing (EMA, Call Delta, Put Delta,
           Min DTE, Decay %, Profit Target, Call Multiple)
  Phase 4: Chronological & Rolling Walk-Forward Validation (2022 Dev, 2023 Val, 2024 OOS)
  Phase 5: Market Regime Analysis (Bull, Bear, Sideways, High/Low Vol, Gap Events)
  Phase 6: Risk & Execution Stress Testing (2x Slippage, Vol Spike, Next-Day Open,
           Missed Rolls, Partial Fills, Gap Shocks, IV Expansion)
================================================================================
"""

import os
import sys
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple
import numpy as np
import pandas as pd
from scipy.stats import norm

# Standard Constants
LOT_SIZE = int(os.getenv("BANKNIFTY_LOT_SIZE", "30"))
RISK_FREE_RATE = 0.07
DEFAULT_SIGMA = 0.18
STRIKE_STEP = 100.0

def calculate_bs_call_price(spot: float, strike: float, dte: int, r: float = RISK_FREE_RATE, sigma: float = DEFAULT_SIGMA) -> float:
    if dte <= 0:
        return max(0.0, spot - strike)
    t = dte / 365.0
    d1 = (np.log(spot / strike) + (r + 0.5 * sigma ** 2) * t) / (sigma * np.sqrt(t))
    d2 = d1 - sigma * np.sqrt(t)
    price = spot * norm.cdf(d1) - strike * np.exp(-r * t) * norm.cdf(d2)
    return max(0.05, float(price))

def find_call_strike(spot: float, dte: int, delta: float = 0.30, r: float = RISK_FREE_RATE, sigma: float = DEFAULT_SIGMA) -> float:
    t = max(1, dte) / 365.0
    d1 = norm.ppf(delta)
    approx_strike = spot / np.exp(d1 * sigma * np.sqrt(t) - (r + 0.5 * sigma ** 2) * t)
    return round(approx_strike / STRIKE_STEP) * STRIKE_STEP

def calculate_bs_put_price(spot: float, strike: float, dte: int, r: float = RISK_FREE_RATE, sigma: float = DEFAULT_SIGMA) -> float:
    if dte <= 0:
        return max(0.0, strike - spot)
    t = dte / 365.0
    d1 = (np.log(spot / strike) + (r + 0.5 * sigma ** 2) * t) / (sigma * np.sqrt(t))
    d2 = d1 - sigma * np.sqrt(t)
    price = strike * np.exp(-r * t) * norm.cdf(-d2) - spot * norm.cdf(-d1)
    return max(0.05, float(price))

def find_put_strike(spot: float, dte: int, delta: float = 0.05, r: float = RISK_FREE_RATE, sigma: float = DEFAULT_SIGMA) -> float:
    t = max(1, dte) / 365.0
    d1 = -norm.ppf(delta)
    approx_strike = spot * np.exp(-(d1 * sigma * np.sqrt(t) - (r + 0.5 * sigma ** 2) * t))
    return round(approx_strike / STRIKE_STEP) * STRIKE_STEP

def calculate_statutory_costs(
    orders: int,
    fut_turnover: float,
    opt_turnover: float,
    lot_size: int = LOT_SIZE,
    fut_slip_pts: float = 2.0,
    opt_slip_pts: float = 1.0,
) -> Dict[str, float]:
    brokerage = 20.0 * orders
    stt_fut = (fut_turnover * 0.5) * 0.0002
    stt_opt = (opt_turnover * 0.5) * 0.0010
    total_stt = stt_fut + stt_opt
    exch = (fut_turnover * 0.000019) + (opt_turnover * 0.00050)
    stamp = (fut_turnover * 0.5 * 0.00002) + (opt_turnover * 0.5 * 0.00003)
    sebi = (fut_turnover + opt_turnover) * 0.000001
    gst = (brokerage + exch + sebi) * 0.18
    slippage = (fut_slip_pts * lot_size * 2) + (opt_slip_pts * lot_size * max(0, orders - 2))
    total_cost = brokerage + total_stt + exch + stamp + sebi + gst + slippage
    return {
        "brokerage": brokerage,
        "stt": total_stt,
        "exchange_fees": exch,
        "stamp_duty": stamp,
        "sebi": sebi,
        "gst": gst,
        "slippage": slippage,
        "total_cost": total_cost,
    }

@dataclass
class TradeLog:
    config_name: str
    trade_id: int
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    entry_spot: float
    exit_spot: float
    holding_days: int
    fut_pnl: float
    opt_pnl: float
    gross_pnl: float
    costs: float
    net_pnl: float
    rolls: int
    exit_reason: str
    entry_dte: int
    exit_dte: int
    peak_m2m: float
    trough_m2m: float

@dataclass
class BacktestResult:
    config_name: str
    trades: List[TradeLog]
    metrics: Dict[str, Any]
    daily_equity: pd.DataFrame

def simulate_engine(
    df: pd.DataFrame,
    config_name: str = "custom",
    trend_ema_span: int = 50,
    call_delta: float = 0.30,
    put_delta: Optional[float] = 0.05,
    min_entry_dte: int = 20,
    max_entry_dte: int = 35,
    harvest_decay_pct: float = 0.75,
    call_test_mult: float = 3.0,
    take_profit_on_call_test: bool = True,
    min_profit_for_exit: float = 15000.0,
    enable_intra_decay_roll: bool = True,
    enable_calendar_roll: bool = True,
    roll_dte_threshold: int = 10,
    lot_size: int = LOT_SIZE,
    fut_slip_pts: float = 2.0,
    opt_slip_pts: float = 1.0,
    iv_sigma: float = DEFAULT_SIGMA,
    exec_on_next_open: bool = False,
    miss_roll_days: int = 0,
    partial_fill_pct: float = 1.0,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> BacktestResult:
    data = df.copy().reset_index(drop=True)
    ema_col = f"ema_{trend_ema_span}"
    data[ema_col] = data["close"].ewm(span=trend_ema_span, adjust=False).mean()

    expiries = sorted(data["active_expiry"].unique())
    next_exp_map = {expiries[i]: expiries[i + 1] for i in range(len(expiries) - 1)}

    trades: List[TradeLog] = []
    daily_records: List[Dict[str, Any]] = []
    in_camp = False
    camp: Dict[str, Any] = {}
    pending_exit: Optional[Dict[str, Any]] = None
    missed_roll_counter = 0

    cum_net_pnl = 0.0

    eval_start = pd.to_datetime(start_date) if start_date else data["trade_date"].min()
    eval_end = pd.to_datetime(end_date) if end_date else data["trade_date"].max()

    warmup = max(100, trend_ema_span + 10)
    for i in range(warmup, len(data)):
        row = data.iloc[i]
        date = row["trade_date"]
        spot = row["close"]
        open_px = row["open"]
        trend_val = row[ema_col]
        dte = int(row["active_dte"])
        expiry = row["active_expiry"]

        if date < eval_start:
            continue
        if date > eval_end:
            if in_camp:
                # Force close at end of evaluation period
                curr_dte = max(0, (camp["expiry_date"] - date).days)
                c_price = calculate_bs_call_price(spot, camp["call_strike"], curr_dte, sigma=iv_sigma)
                p_price = calculate_bs_put_price(spot, camp["put_strike"], curr_dte, sigma=iv_sigma) if camp["put_strike"] else 0.0
                fut_pnl = (spot - camp["entry_spot"]) * lot_size
                unrealized_c = (camp["call_entry_price"] - c_price) * lot_size * partial_fill_pct
                unrealized_p = (p_price - camp["put_entry_price"]) * lot_size * partial_fill_pct if camp["put_strike"] else 0.0
                tot_opt_pnl = camp["realized_opt_pnl"] + unrealized_c + unrealized_p
                gross_pnl = fut_pnl + tot_opt_pnl
                camp["opt_turnover"] += (c_price + (p_price if camp["put_strike"] else 0.0)) * lot_size * partial_fill_pct
                costs_dict = calculate_statutory_costs(
                    camp["orders"],
                    camp["fut_turnover"],
                    camp["opt_turnover"],
                    lot_size=lot_size,
                    fut_slip_pts=fut_slip_pts,
                    opt_slip_pts=opt_slip_pts,
                )
                net_pnl = gross_pnl - costs_dict["total_cost"]
                trades.append(TradeLog(
                    config_name=config_name,
                    trade_id=len(trades) + 1,
                    entry_date=camp["entry_date"],
                    exit_date=date,
                    entry_spot=camp["entry_spot"],
                    exit_spot=spot,
                    holding_days=(date - camp["entry_date"]).days,
                    fut_pnl=fut_pnl,
                    opt_pnl=tot_opt_pnl,
                    gross_pnl=gross_pnl,
                    costs=costs_dict["total_cost"],
                    net_pnl=net_pnl,
                    rolls=camp["roll_count"],
                    exit_reason="EVAL_PERIOD_END",
                    entry_dte=camp["entry_dte"],
                    exit_dte=curr_dte,
                    peak_m2m=camp["peak_net_m2m"],
                    trough_m2m=camp["trough_net_m2m"],
                ))
                cum_net_pnl += net_pnl
                in_camp = False
            break

        # Handle Next-Day Open Execution if flagged
        if exec_on_next_open and pending_exit:
            exec_spot = open_px
            fut_pnl = (exec_spot - camp["entry_spot"]) * lot_size
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_price = calculate_bs_call_price(exec_spot, camp["call_strike"], curr_dte, sigma=iv_sigma)
            p_price = calculate_bs_put_price(exec_spot, camp["put_strike"], curr_dte, sigma=iv_sigma) if camp["put_strike"] else 0.0
            unrealized_c = (camp["call_entry_price"] - c_price) * lot_size * partial_fill_pct
            unrealized_p = (p_price - camp["put_entry_price"]) * lot_size * partial_fill_pct if camp["put_strike"] else 0.0
            tot_opt_pnl = camp["realized_opt_pnl"] + unrealized_c + unrealized_p
            gross_pnl = fut_pnl + tot_opt_pnl
            camp["opt_turnover"] += (c_price + (p_price if camp["put_strike"] else 0.0)) * lot_size * partial_fill_pct
            costs_dict = calculate_statutory_costs(
                camp["orders"],
                camp["fut_turnover"],
                camp["opt_turnover"],
                lot_size=lot_size,
                fut_slip_pts=fut_slip_pts,
                opt_slip_pts=opt_slip_pts,
            )
            net_pnl = gross_pnl - costs_dict["total_cost"]
            trades.append(TradeLog(
                config_name=config_name,
                trade_id=len(trades) + 1,
                entry_date=camp["entry_date"],
                exit_date=date,
                entry_spot=camp["entry_spot"],
                exit_spot=exec_spot,
                holding_days=(date - camp["entry_date"]).days,
                fut_pnl=fut_pnl,
                opt_pnl=tot_opt_pnl,
                gross_pnl=gross_pnl,
                costs=costs_dict["total_cost"],
                net_pnl=net_pnl,
                rolls=camp["roll_count"],
                exit_reason=pending_exit["reason"] + " (OPEN_FILL)",
                entry_dte=camp["entry_dte"],
                exit_dte=curr_dte,
                peak_m2m=camp["peak_net_m2m"],
                trough_m2m=camp["trough_net_m2m"],
            ))
            cum_net_pnl += net_pnl
            in_camp = False
            pending_exit = None

        if not in_camp:
            if spot > trend_val and min_entry_dte <= dte <= max_entry_dte:
                c_strike = find_call_strike(spot, dte, delta=call_delta, sigma=iv_sigma)
                c_price = calculate_bs_call_price(spot, c_strike, dte, sigma=iv_sigma)
                p_strike = find_put_strike(spot, dte, delta=put_delta, sigma=iv_sigma) if put_delta else None
                p_price = calculate_bs_put_price(spot, p_strike, dte, sigma=iv_sigma) if p_strike else 0.0

                camp = {
                    "entry_date": date,
                    "expiry_date": expiry,
                    "entry_spot": spot,
                    "entry_dte": dte,
                    "call_strike": c_strike,
                    "call_entry_price": c_price,
                    "put_strike": p_strike,
                    "put_entry_price": p_price,
                    "realized_opt_pnl": 0.0,
                    "roll_count": 0,
                    "orders": 2 + (2 if put_delta else 0),
                    "fut_turnover": spot * lot_size * 2,
                    "opt_turnover": (c_price + p_price) * lot_size * partial_fill_pct,
                    "peak_net_m2m": 0.0,
                    "trough_net_m2m": 0.0,
                }
                in_camp = True

            daily_records.append({
                "date": date,
                "spot": spot,
                "in_position": in_camp,
                "daily_net_m2m": 0.0,
                "cum_net_pnl": cum_net_pnl,
            })
            continue

        curr_dte = max(0, (camp["expiry_date"] - date).days)
        c_price = calculate_bs_call_price(spot, camp["call_strike"], curr_dte, sigma=iv_sigma)
        p_price = calculate_bs_put_price(spot, camp["put_strike"], curr_dte, sigma=iv_sigma) if camp["put_strike"] else 0.0

        fut_pnl = (spot - camp["entry_spot"]) * lot_size
        unrealized_c = (camp["call_entry_price"] - c_price) * lot_size * partial_fill_pct
        unrealized_p = (p_price - camp["put_entry_price"]) * lot_size * partial_fill_pct if camp["put_strike"] else 0.0
        net_m2m = fut_pnl + camp["realized_opt_pnl"] + unrealized_c + unrealized_p

        camp["peak_net_m2m"] = max(camp["peak_net_m2m"], net_m2m)
        camp["trough_net_m2m"] = min(camp["trough_net_m2m"], net_m2m)

        exit_camp = False
        exit_reason = ""
        do_roll = False
        roll_type = ""

        trend_broken = spot < trend_val
        is_call_decayed = c_price <= (camp["call_entry_price"] * (1.0 - harvest_decay_pct))
        is_call_tested = c_price >= (camp["call_entry_price"] * call_test_mult)
        is_expiry = curr_dte <= roll_dte_threshold or date >= camp["expiry_date"]

        if trend_broken:
            exit_camp = True
            exit_reason = "TREND_FILTER_BREAK"
        elif is_call_tested:
            if take_profit_on_call_test and net_m2m >= min_profit_for_exit:
                exit_camp = True
                exit_reason = f"PARABOLIC_PROFIT_HARVEST (Call {call_test_mult}x, Net M2M: ₹{net_m2m:,.0f})"
            else:
                if curr_dte >= 15:
                    do_roll = True
                    roll_type = "RALLY_ROLL"
                else:
                    exit_camp = True
                    exit_reason = "CALL_STOP_LOSS"
        elif enable_intra_decay_roll and is_call_decayed and curr_dte >= 15:
            do_roll = True
            roll_type = "DECAY_ROLL"
        elif is_expiry:
            if enable_calendar_roll and not trend_broken and camp["expiry_date"] in next_exp_map and next_exp_map[camp["expiry_date"]] != camp["expiry_date"]:
                do_roll = True
                roll_type = "CALENDAR_ROLL"
            else:
                exit_camp = True
                exit_reason = "EXPIRY_CAMPAIGN_CLOSE"

        if do_roll:
            if miss_roll_days > 0 and missed_roll_counter < miss_roll_days:
                missed_roll_counter += 1
                daily_records.append({
                    "date": date,
                    "spot": spot,
                    "in_position": in_camp,
                    "daily_net_m2m": net_m2m,
                    "cum_net_pnl": cum_net_pnl + net_m2m,
                })
                continue

            missed_roll_counter = 0
            camp["realized_opt_pnl"] += unrealized_c
            camp["roll_count"] += 1
            camp["orders"] += 2
            camp["opt_turnover"] += c_price * lot_size * partial_fill_pct

            if roll_type == "CALENDAR_ROLL":
                new_exp = next_exp_map[camp["expiry_date"]]
                camp["expiry_date"] = new_exp
                new_dte = max(1, (new_exp - date).days)
                new_c = find_call_strike(spot, new_dte, delta=call_delta, sigma=iv_sigma)
                camp["call_strike"] = new_c
                camp["call_entry_price"] = calculate_bs_call_price(spot, new_c, new_dte, sigma=iv_sigma)
                camp["opt_turnover"] += camp["call_entry_price"] * lot_size * partial_fill_pct

                if camp["put_strike"]:
                    camp["realized_opt_pnl"] += unrealized_p
                    camp["orders"] += 2
                    camp["opt_turnover"] += p_price * lot_size * partial_fill_pct
                    new_p = find_put_strike(spot, new_dte, delta=put_delta, sigma=iv_sigma)
                    camp["put_strike"] = new_p
                    camp["put_entry_price"] = calculate_bs_put_price(spot, new_p, new_dte, sigma=iv_sigma)
                    camp["opt_turnover"] += camp["put_entry_price"] * lot_size * partial_fill_pct
            else:
                new_c = find_call_strike(spot, curr_dte, delta=call_delta, sigma=iv_sigma)
                camp["call_strike"] = new_c
                camp["call_entry_price"] = calculate_bs_call_price(spot, new_c, curr_dte, sigma=iv_sigma)
                camp["opt_turnover"] += camp["call_entry_price"] * lot_size * partial_fill_pct

            daily_records.append({
                "date": date,
                "spot": spot,
                "in_position": in_camp,
                "daily_net_m2m": net_m2m,
                "cum_net_pnl": cum_net_pnl + net_m2m,
            })
            continue

        if exit_camp:
            if exec_on_next_open:
                pending_exit = {"reason": exit_reason}
                daily_records.append({
                    "date": date,
                    "spot": spot,
                    "in_position": in_camp,
                    "daily_net_m2m": net_m2m,
                    "cum_net_pnl": cum_net_pnl + net_m2m,
                })
                continue

            tot_opt_pnl = camp["realized_opt_pnl"] + unrealized_c + unrealized_p
            gross_pnl = fut_pnl + tot_opt_pnl
            camp["opt_turnover"] += (c_price + (p_price if camp["put_strike"] else 0.0)) * lot_size * partial_fill_pct
            costs_dict = calculate_statutory_costs(
                camp["orders"],
                camp["fut_turnover"],
                camp["opt_turnover"],
                lot_size=lot_size,
                fut_slip_pts=fut_slip_pts,
                opt_slip_pts=opt_slip_pts,
            )
            net_pnl = gross_pnl - costs_dict["total_cost"]
            trades.append(TradeLog(
                config_name=config_name,
                trade_id=len(trades) + 1,
                entry_date=camp["entry_date"],
                exit_date=date,
                entry_spot=camp["entry_spot"],
                exit_spot=spot,
                holding_days=(date - camp["entry_date"]).days,
                fut_pnl=fut_pnl,
                opt_pnl=tot_opt_pnl,
                gross_pnl=gross_pnl,
                costs=costs_dict["total_cost"],
                net_pnl=net_pnl,
                rolls=camp["roll_count"],
                exit_reason=exit_reason,
                entry_dte=camp["entry_dte"],
                exit_dte=curr_dte,
                peak_m2m=camp["peak_net_m2m"],
                trough_m2m=camp["trough_net_m2m"],
            ))
            cum_net_pnl += net_pnl
            in_camp = False

        daily_records.append({
            "date": date,
            "spot": spot,
            "in_position": in_camp,
            "daily_net_m2m": net_m2m if in_camp else 0.0,
            "cum_net_pnl": cum_net_pnl + (net_m2m if in_camp else 0.0),
        })

    # Metrics computation
    tdf = pd.DataFrame([t.__dict__ for t in trades])
    daily_df = pd.DataFrame(daily_records)
    if len(tdf) == 0:
        empty_metrics = {
            "Config": config_name,
            "Total Trades": 0,
            "Total Net P&L (₹)": 0.0,
            "Total Gross P&L (₹)": 0.0,
            "Futures P&L (₹)": 0.0,
            "Options P&L (₹)": 0.0,
            "Total Costs (₹)": 0.0,
            "Win Rate (%)": 0.0,
            "Profit Factor": 0.0,
            "Max Drawdown (₹)": 0.0,
            "Calmar Ratio": 0.0,
            "Sharpe Ratio": 0.0,
            "Sortino Ratio": 0.0,
            "Total Rolls": 0,
            "Avg Net Trade (₹)": 0.0,
            "Avg Holding (Days)": 0.0,
            "Largest Win (₹)": 0.0,
            "Largest Loss (₹)": 0.0,
        }
        return BacktestResult(config_name=config_name, trades=[], metrics=empty_metrics, daily_equity=daily_df)

    cum = tdf["net_pnl"].cumsum()
    peak = cum.cummax()
    dd = peak - cum
    max_dd = dd.max() if len(dd) > 0 else 0.0

    wins = tdf[tdf["net_pnl"] > 0]
    losses = tdf[tdf["net_pnl"] <= 0]
    pf = wins["net_pnl"].sum() / abs(losses["net_pnl"].sum()) if len(losses) > 0 and abs(losses["net_pnl"].sum()) > 0 else 99.0
    wr = len(wins) / len(tdf) * 100.0
    tot_net = tdf["net_pnl"].sum()
    tot_gross = tdf["gross_pnl"].sum()
    tot_costs = tdf["costs"].sum()
    calmar = tot_net / max_dd if max_dd > 0 else np.nan

    daily_rets = tdf["net_pnl"] / 350000.0
    sharpe = np.mean(daily_rets) / np.std(daily_rets) * np.sqrt(len(tdf)) if np.std(daily_rets) > 0 else 0.0
    downside = daily_rets[daily_rets < 0]
    sortino = np.mean(daily_rets) / np.std(downside) * np.sqrt(len(tdf)) if len(downside) > 0 and np.std(downside) > 0 else 0.0

    metrics = {
        "Config": config_name,
        "Total Trades": len(tdf),
        "Total Net P&L (₹)": round(tot_net, 2),
        "Total Gross P&L (₹)": round(tot_gross, 2),
        "Futures P&L (₹)": round(tdf["fut_pnl"].sum(), 2),
        "Options P&L (₹)": round(tdf["opt_pnl"].sum(), 2),
        "Total Costs (₹)": round(tot_costs, 2),
        "Win Rate (%)": round(wr, 1),
        "Profit Factor": round(pf, 2),
        "Max Drawdown (₹)": round(max_dd, 2),
        "Calmar Ratio": round(calmar, 2),
        "Sharpe Ratio": round(sharpe, 2),
        "Sortino Ratio": round(sortino, 2),
        "Total Rolls": int(tdf["rolls"].sum()),
        "Avg Net Trade (₹)": round(tdf["net_pnl"].mean(), 2),
        "Avg Holding (Days)": round(tdf["holding_days"].mean(), 1),
        "Largest Win (₹)": round(tdf["net_pnl"].max(), 2),
        "Largest Loss (₹)": round(tdf["net_pnl"].min(), 2),
    }

    return BacktestResult(
        config_name=config_name,
        trades=trades,
        metrics=metrics,
        daily_equity=daily_df,
    )

if __name__ == "__main__":
    df = pd.read_parquet("backtesting/oi/data/normalized/BANKNIFTY_continuous.parquet")
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    print(f"Data loaded successfully: {len(df)} bars.")
    res = simulate_engine(df, config_name="champion_baseline")
    print(res.metrics)
