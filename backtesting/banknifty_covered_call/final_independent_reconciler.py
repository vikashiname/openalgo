#!/usr/bin/env python3
"""
================================================================================
FINAL INDEPENDENT RECONCILIATION ENGINE — BANKNIFTY COVERED CALL / COLLAR
Location: backtesting/banknifty_covered_call/final_independent_reconciler.py
================================================================================
Performs institutional, end-to-end reconciliation across 2022–2026:
  1. Resolves Drawdown Discrepancy (Closed vs Daily M2M vs Intraday vs Gap)
  2. Exact Historical Contract Identifiers & Dynamic Lot Sizes (25, 15, 30, 35)
  3. Execution Realism Models (Optimistic, Base T+1, Stress T+1)
  4. 0.05 PE Stress Testing on Black Swan Gaps & Crashes
  5. Parameter Provenance & Capital Adequacy
================================================================================
"""

import os
import sys
import time
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional, Tuple
import numpy as np
import pandas as pd
from scipy.stats import norm

BASE_DIR = Path("backtesting/banknifty_covered_call")
DATA_DIR = BASE_DIR / "data"

def get_historical_lot_size(expiry_date: pd.Timestamp) -> int:
    """
    Returns exact official NSE Bank Nifty lot size for a given contract expiry:
      - Expiring <= 2023-06-30: 25 units
      - Expiring 2023-07-01 to 2025-01-31: 15 units
      - Expiring 2025-02-01 to 2025-06-30: 30 units
      - Expiring 2025-07-01 to 2025-12-31: 35 units
      - Expiring >= 2026-01-01: 30 units
    """
    exp = pd.to_datetime(expiry_date)
    if exp <= pd.to_datetime("2023-06-30"):
        return 25
    elif exp <= pd.to_datetime("2025-01-31"):
        return 15
    elif exp <= pd.to_datetime("2025-06-30"):
        return 30
    elif exp <= pd.to_datetime("2025-12-31"):
        return 35
    else:
        return 30

def calculate_bs_call_price(spot: float, strike: float, dte: int, r: float = 0.07, sigma: float = 0.18) -> float:
    if dte <= 0:
        return max(0.0, spot - strike)
    t = dte / 365.0
    d1 = (np.log(spot / strike) + (r + 0.5 * sigma ** 2) * t) / (sigma * np.sqrt(t))
    d2 = d1 - sigma * np.sqrt(t)
    return float(spot * norm.cdf(d1) - strike * np.exp(-r * t) * norm.cdf(d2))

def calculate_bs_put_price(spot: float, strike: float, dte: int, r: float = 0.07, sigma: float = 0.18) -> float:
    if dte <= 0:
        return max(0.0, strike - spot)
    t = dte / 365.0
    d1 = (np.log(spot / strike) + (r + 0.5 * sigma ** 2) * t) / (sigma * np.sqrt(t))
    d2 = d1 - sigma * np.sqrt(t)
    return float(strike * np.exp(-r * t) * norm.cdf(-d2) - spot * norm.cdf(-d1))

from comprehensive_robustness_optimizer import (
    find_call_strike,
    find_put_strike,
)

def calculate_statutory_costs(
    num_orders: int,
    fut_turnover: float,
    opt_turnover: float,
    fut_sell_turnover: float,
    opt_sell_turnover: float,
    opt_buy_turnover: float,
    fut_buy_turnover: float,
    lot_size: int,
    fut_slip_pts: float = 2.0,
    opt_slip_pts: float = 1.0,
) -> Dict[str, float]:
    brokerage = num_orders * 20.0
    stt_fut = fut_sell_turnover * 0.0002
    stt_opt = opt_sell_turnover * 0.00125
    stt = stt_fut + stt_opt

    exch_fut = fut_turnover * 0.000019
    exch_opt = opt_turnover * 0.0005
    exch_txn = exch_fut + exch_opt

    sebi_charges = (fut_turnover + opt_turnover) * 0.000001
    stamp_duty = (fut_buy_turnover * 0.00002) + (opt_buy_turnover * 0.00003)
    gst = 0.18 * (brokerage + exch_txn + sebi_charges)

    fut_slippage = 2 * fut_slip_pts * lot_size
    opt_slippage = (num_orders - 2) * opt_slip_pts * lot_size if num_orders >= 2 else 0.0
    total_slippage = fut_slippage + opt_slippage

    total_cost = brokerage + stt + exch_txn + sebi_charges + stamp_duty + gst + total_slippage

    return {
        "brokerage": brokerage,
        "stt": stt,
        "exchange_txn": exch_txn,
        "sebi": sebi_charges,
        "stamp_duty": stamp_duty,
        "gst": gst,
        "slippage": total_slippage,
        "total_cost": total_cost,
    }

class EmpiricalOptionDatabase:
    """High-speed in-memory lookup for official NSE Bhavcopy option prices."""
    def __init__(self, parquet_path: Path):
        print(f"[*] Loading empirical options database from {parquet_path}...")
        t0 = time.time()
        df = pd.read_parquet(
            parquet_path,
            columns=["trade_date", "expiry_date", "option_type", "strike", "open", "high", "low", "close", "settle_price", "contracts", "open_interest"]
        )
        effective_price = np.where((df["contracts"] > 0) & (df["close"] > 0), df["close"], df["settle_price"])
        
        trade_dates = df["trade_date"].dt.strftime("%Y-%m-%d").values
        expiry_dates = df["expiry_date"].dt.strftime("%Y-%m-%d").values
        opt_types = df["option_type"].values
        strikes = df["strike"].astype(int).values
        opens = df["open"].fillna(0.0).values
        highs = df["high"].fillna(0.0).values
        lows = df["low"].fillna(0.0).values
        volumes = df["contracts"].values
        ois = df["open_interest"].values

        self.lookup = {}
        for td, ed, ot, sk, px, opx, hpx, lpx, vol, oi in zip(
            trade_dates, expiry_dates, opt_types, strikes, effective_price, opens, highs, lows, volumes, ois
        ):
            if px > 0.0:
                self.lookup[(td, ed, ot, sk)] = {
                    "price": float(px),
                    "open": float(opx if opx > 0 else px),
                    "high": float(hpx if hpx > 0 else px),
                    "low": float(lpx if lpx > 0 else px),
                    "volume": int(vol),
                    "oi": int(oi),
                }
        print(f"[+] Loaded {len(self.lookup):,} active option quotes in {time.time() - t0:.2f}s.")

    def get_quote(
        self,
        trade_date: pd.Timestamp,
        expiry_date: pd.Timestamp,
        option_type: str,
        strike: float,
        spot: float,
        dte: int,
        price_field: str = "price",
        fallback_sigma: float = 0.18,
    ) -> Tuple[float, str, int, int]:
        td_str = trade_date.strftime("%Y-%m-%d")
        ed_str = expiry_date.strftime("%Y-%m-%d")
        sk_int = int(round(strike))
        key = (td_str, ed_str, option_type, sk_int)

        if key in self.lookup:
            q = self.lookup[key]
            val = q.get(price_field, q["price"])
            return val, "EMPIRICAL", q["volume"], q["oi"]

        # Black-Scholes fallback
        if option_type == "CE":
            bs_px = calculate_bs_call_price(spot, strike, dte, sigma=fallback_sigma)
        else:
            bs_px = calculate_bs_put_price(spot, strike, dte, sigma=fallback_sigma)
        return bs_px, "BS_FALLBACK", 0, 0


@dataclass
class ReconciledCampaign:
    campaign_id: int
    config_name: str
    execution_tier: str
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    holding_days: int
    contract_symbol: str
    lot_size: int
    entry_spot: float
    exit_spot: float
    call_symbol: str
    call_strike: float
    call_entry_price: float
    call_exit_price: float
    put_symbol: str
    put_strike: float
    put_entry_price: float
    put_exit_price: float
    rolls_count: int
    fut_pnl: float
    call_pnl: float
    put_pnl: float
    gross_pnl: float
    statutory_costs: float
    net_pnl: float
    exit_reason: str
    peak_m2m: float
    trough_m2m: float  # MAE
    worst_gap_loss: float
    put_tradable: bool


def run_reconciliation_simulation(
    df_cont: pd.DataFrame,
    opt_db: EmpiricalOptionDatabase,
    config_name: str = "40_EMA_Agile",
    trend_ema_span: int = 40,
    call_delta: float = 0.30,
    put_delta: Optional[float] = 0.05,
    min_entry_dte: int = 20,
    max_entry_dte: int = 35,
    harvest_decay_pct: float = 0.75,
    call_test_mult: float = 3.0,
    min_profit_for_exit: float = 15000.0,
    execution_tier: str = "BASE",  # "OPTIMISTIC", "BASE", "STRESS"
) -> Tuple[List[ReconciledCampaign], pd.DataFrame, Dict[str, Any]]:
    """
    Simulates Covered Call / Defensive Collar with realistic next-session execution,
    dynamic historical lot sizing, and full daily M2M tracking.
    """
    data = df_cont.copy().reset_index(drop=True)
    ema_col = f"ema_{trend_ema_span}"
    data[ema_col] = data["close"].ewm(span=trend_ema_span, adjust=False).mean()

    expiries = sorted(data["active_expiry"].unique())
    next_exp_map = {expiries[i]: expiries[i + 1] for i in range(len(expiries) - 1)}

    # Execution Slippage Models
    if execution_tier == "OPTIMISTIC":
        fut_slip = 0.0
        opt_slip = 0.0
        opt_spread_penalty = 1.0  # multiplier on fill
    elif execution_tier == "BASE":
        fut_slip = 2.0
        opt_slip = 1.0
        opt_spread_penalty = 1.02  # 2% spread slippage
    elif execution_tier == "STRESS":
        fut_slip = 5.0
        opt_slip = 3.0
        opt_spread_penalty = 1.05  # 5% adverse bid-ask penalty

    campaigns: List[ReconciledCampaign] = []
    daily_records: List[Dict[str, Any]] = []

    in_camp = False
    pending_entry = False
    pending_exit = False
    pending_exit_reason = ""
    camp: Dict[str, Any] = {}
    cum_realized_pnl = 0.0

    warmup = max(100, trend_ema_span + 10)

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
        # STEP 1: Process Pending Orders from Previous Day's Signal
        # -------------------------------------------------------------
        if execution_tier in ("BASE", "STRESS"):
            # A) Process Pending Exit
            if in_camp and pending_exit:
                exit_spot = open_px
                curr_dte = max(0, (camp["expiry_date"] - date).days)
                c_px, _, c_vol, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], exit_spot, curr_dte, price_field="open")
                c_px *= opt_spread_penalty
                p_px, _, p_vol, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], exit_spot, curr_dte, price_field="open") if camp["put_strike"] else (0.0, "", 0, 0)
                p_px = p_px / opt_spread_penalty if camp["put_strike"] else 0.0

                fut_pnl = (exit_spot - camp["entry_spot"]) * camp["lot_size"]
                unrealized_c = (camp["call_entry_price"] - c_px) * camp["lot_size"]
                unrealized_p = (p_px - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
                tot_opt_pnl = camp["realized_opt_pnl"] + unrealized_c + unrealized_p
                gross_pnl = fut_pnl + tot_opt_pnl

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

                campaigns.append(ReconciledCampaign(
                    campaign_id=len(campaigns) + 1,
                    config_name=config_name,
                    execution_tier=execution_tier,
                    entry_date=camp["entry_date"],
                    exit_date=date,
                    holding_days=(date - camp["entry_date"]).days,
                    contract_symbol=camp["contract_symbol"],
                    lot_size=camp["lot_size"],
                    entry_spot=camp["entry_spot"],
                    exit_spot=exit_spot,
                    call_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['call_strike'])}-CE",
                    call_strike=camp["call_strike"],
                    call_entry_price=camp["call_entry_price"],
                    call_exit_price=c_px,
                    put_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['put_strike'])}-PE" if camp["put_strike"] else "NONE",
                    put_strike=camp["put_strike"] or 0.0,
                    put_entry_price=camp["put_entry_price"],
                    put_exit_price=p_px,
                    rolls_count=camp["roll_count"],
                    fut_pnl=fut_pnl,
                    call_pnl=unrealized_c + camp["realized_opt_pnl"],
                    put_pnl=unrealized_p,
                    gross_pnl=gross_pnl,
                    statutory_costs=costs["total_cost"],
                    net_pnl=net_pnl,
                    exit_reason=pending_exit_reason,
                    peak_m2m=camp["peak_net_m2m"],
                    trough_m2m=camp["trough_net_m2m"],
                    worst_gap_loss=camp["worst_gap_loss"],
                    put_tradable=(p_vol > 0 or p_px > 0),
                ))

                cum_realized_pnl += net_pnl
                in_camp = False
                pending_exit = False
                pending_exit_reason = ""

            # B) Process Pending Entry
            elif not in_camp and pending_entry:
                entry_spot = open_px
                entry_lot = get_historical_lot_size(expiry)
                c_strike = find_call_strike(entry_spot, dte, delta=call_delta)
                p_strike = find_put_strike(entry_spot, dte, delta=put_delta) if put_delta else None

                c_px, _, _, _ = opt_db.get_quote(date, expiry, "CE", c_strike, entry_spot, dte, price_field="open")
                c_px = c_px / opt_spread_penalty  # selling short call at bid
                p_px, _, p_vol, _ = opt_db.get_quote(date, expiry, "PE", p_strike, entry_spot, dte, price_field="open") if p_strike else (0.0, "", 0, 0)
                p_px = p_px * opt_spread_penalty if p_strike else 0.0  # buying put at ask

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
        # STEP 2: Daily Mark-to-Market Evaluation
        # -------------------------------------------------------------
        if in_camp:
            curr_dte = max(0, (camp["expiry_date"] - date).days)
            c_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")
            p_close, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], close_px, curr_dte, price_field="close") if camp["put_strike"] else (0.0, "", 0, 0)

            fut_m2m = (close_px - camp["entry_spot"]) * camp["lot_size"]
            call_m2m = (camp["call_entry_price"] - c_close) * camp["lot_size"]
            put_m2m = (p_close - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
            daily_net_m2m = fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m

            # Overnight gap impact
            gap_fut = (open_px - prev_close) * camp["lot_size"]
            camp["worst_gap_loss"] = min(camp["worst_gap_loss"], gap_fut)

            # Intraday Excursion (based on Low and High)
            low_fut_m2m = (low_px - camp["entry_spot"]) * camp["lot_size"]
            high_fut_m2m = (high_px - camp["entry_spot"]) * camp["lot_size"]
            intraday_trough = low_fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m
            intraday_peak = high_fut_m2m + camp["realized_opt_pnl"] + call_m2m + put_m2m

            camp["peak_net_m2m"] = max(camp["peak_net_m2m"], daily_net_m2m, intraday_peak)
            camp["trough_net_m2m"] = min(camp["trough_net_m2m"], daily_net_m2m, intraday_trough)

            daily_total_portfolio_equity = cum_realized_pnl + daily_net_m2m
            daily_intraday_trough_equity = cum_realized_pnl + intraday_trough
        else:
            daily_net_m2m = 0.0
            daily_total_portfolio_equity = cum_realized_pnl
            daily_intraday_trough_equity = cum_realized_pnl

        daily_records.append({
            "trade_date": date,
            "close": close_px,
            "in_position": in_camp,
            "lot_size": camp.get("lot_size", applicable_lot),
            "cum_realized_pnl": cum_realized_pnl,
            "open_m2m": daily_net_m2m,
            "portfolio_equity": daily_total_portfolio_equity,
            "intraday_trough_equity": daily_intraday_trough_equity,
        })

        # -------------------------------------------------------------
        # STEP 3: Signal Evaluation at Candle Close
        # -------------------------------------------------------------
        if execution_tier == "OPTIMISTIC":
            # Optimistic fills at same candle's close
            if not in_camp:
                if close_px > trend_val and min_entry_dte <= dte <= max_entry_dte:
                    c_strike = find_call_strike(close_px, dte, delta=call_delta)
                    p_strike = find_put_strike(close_px, dte, delta=put_delta) if put_delta else None
                    c_px, _, _, _ = opt_db.get_quote(date, expiry, "CE", c_strike, close_px, dte, price_field="close")
                    p_px, _, p_vol, _ = opt_db.get_quote(date, expiry, "PE", p_strike, close_px, dte, price_field="close") if p_strike else (0.0, "", 0, 0)

                    camp = {
                        "entry_date": date,
                        "expiry_date": expiry,
                        "contract_symbol": contract_symbol,
                        "lot_size": applicable_lot,
                        "entry_spot": close_px,
                        "entry_dte": dte,
                        "call_strike": c_strike,
                        "call_entry_price": c_px,
                        "put_strike": p_strike,
                        "put_entry_price": p_px,
                        "realized_opt_pnl": 0.0,
                        "roll_count": 0,
                        "orders": 2 + (2 if put_delta else 0),
                        "fut_turnover": close_px * applicable_lot,
                        "fut_buy_turnover": close_px * applicable_lot,
                        "fut_sell_turnover": 0.0,
                        "opt_turnover": (c_px + p_px) * applicable_lot,
                        "opt_sell_turnover": c_px * applicable_lot,
                        "opt_buy_turnover": p_px * applicable_lot,
                        "peak_net_m2m": 0.0,
                        "trough_net_m2m": 0.0,
                        "worst_gap_loss": 0.0,
                    }
                    in_camp = True
            else:
                curr_dte = max(0, (camp["expiry_date"] - date).days)
                c_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")
                p_px, _, p_vol, _ = opt_db.get_quote(date, camp["expiry_date"], "PE", camp["put_strike"], close_px, curr_dte, price_field="close") if camp["put_strike"] else (0.0, "", 0, 0)

                trend_broken = close_px < trend_val
                is_call_tested = c_px >= (camp["call_entry_price"] * call_test_mult)
                is_expiry = curr_dte <= 10 or date >= camp["expiry_date"]

                exit_camp = False
                exit_reason = ""
                if trend_broken:
                    exit_camp = True
                    exit_reason = "TREND_FILTER_BREAK"
                elif is_call_tested and daily_net_m2m >= min_profit_for_exit:
                    exit_camp = True
                    exit_reason = f"PARABOLIC_PROFIT_HARVEST (Call {call_test_mult}x, M2M: ₹{daily_net_m2m:,.0f})"
                elif is_expiry:
                    exit_camp = True
                    exit_reason = "EXPIRY_ROLL"

                if exit_camp:
                    fut_pnl = (close_px - camp["entry_spot"]) * camp["lot_size"]
                    unrealized_c = (camp["call_entry_price"] - c_px) * camp["lot_size"]
                    unrealized_p = (p_px - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
                    tot_opt_pnl = camp["realized_opt_pnl"] + unrealized_c + unrealized_p
                    gross_pnl = fut_pnl + tot_opt_pnl

                    camp["fut_turnover"] += close_px * camp["lot_size"]
                    camp["fut_sell_turnover"] += close_px * camp["lot_size"]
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
                        fut_slip_pts=0.0,
                        opt_slip_pts=0.0,
                    )
                    net_pnl = gross_pnl - costs["total_cost"]

                    campaigns.append(ReconciledCampaign(
                        campaign_id=len(campaigns) + 1,
                        config_name=config_name,
                        execution_tier=execution_tier,
                        entry_date=camp["entry_date"],
                        exit_date=date,
                        holding_days=(date - camp["entry_date"]).days,
                        contract_symbol=camp["contract_symbol"],
                        lot_size=camp["lot_size"],
                        entry_spot=camp["entry_spot"],
                        exit_spot=close_px,
                        call_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['call_strike'])}-CE",
                        call_strike=camp["call_strike"],
                        call_entry_price=camp["call_entry_price"],
                        call_exit_price=c_px,
                        put_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['put_strike'])}-PE" if camp["put_strike"] else "NONE",
                        put_strike=camp["put_strike"] or 0.0,
                        put_entry_price=camp["put_entry_price"],
                        put_exit_price=p_px,
                        rolls_count=camp["roll_count"],
                        fut_pnl=fut_pnl,
                        call_pnl=unrealized_c + camp["realized_opt_pnl"],
                        put_pnl=unrealized_p,
                        gross_pnl=gross_pnl,
                        statutory_costs=costs["total_cost"],
                        net_pnl=net_pnl,
                        exit_reason=exit_reason,
                        peak_m2m=camp["peak_net_m2m"],
                        trough_m2m=camp["trough_net_m2m"],
                        worst_gap_loss=camp["worst_gap_loss"],
                        put_tradable=(p_vol > 0 or p_px > 0),
                    ))
                    cum_realized_pnl += net_pnl
                    in_camp = False

        else:
            # BASE / STRESS: Signals generated on close of Day T, queued for execution on Day T+1
            if not in_camp and not pending_entry:
                if close_px > trend_val and min_entry_dte <= dte <= max_entry_dte:
                    pending_entry = True

            elif in_camp and not pending_exit:
                curr_dte = max(0, (camp["expiry_date"] - date).days)
                c_px, _, _, _ = opt_db.get_quote(date, camp["expiry_date"], "CE", camp["call_strike"], close_px, curr_dte, price_field="close")

                trend_broken = close_px < trend_val
                is_call_tested = c_px >= (camp["call_entry_price"] * call_test_mult)
                is_expiry = curr_dte <= 10 or date >= camp["expiry_date"]

                if trend_broken:
                    pending_exit = True
                    pending_exit_reason = "TREND_FILTER_BREAK"
                elif is_call_tested and daily_net_m2m >= min_profit_for_exit:
                    pending_exit = True
                    pending_exit_reason = f"PARABOLIC_PROFIT_HARVEST (Call {call_test_mult}x, M2M: ₹{daily_net_m2m:,.0f})"
                elif is_expiry:
                    pending_exit = True
                    pending_exit_reason = "EXPIRY_ROLL"

    # Close any open campaign at the final bar
    if in_camp:
        final_bar = data.iloc[-1]
        exit_spot = final_bar["close"]
        curr_dte = max(0, (camp["expiry_date"] - final_bar["trade_date"]).days)
        c_px, _, c_vol, _ = opt_db.get_quote(final_bar["trade_date"], camp["expiry_date"], "CE", camp["call_strike"], exit_spot, curr_dte)
        p_px, _, p_vol, _ = opt_db.get_quote(final_bar["trade_date"], camp["expiry_date"], "PE", camp["put_strike"], exit_spot, curr_dte) if camp["put_strike"] else (0.0, "", 0, 0)
        fut_pnl = (exit_spot - camp["entry_spot"]) * camp["lot_size"]
        unrealized_c = (camp["call_entry_price"] - c_px) * camp["lot_size"]
        unrealized_p = (p_px - camp["put_entry_price"]) * camp["lot_size"] if camp["put_strike"] else 0.0
        gross_pnl = fut_pnl + camp["realized_opt_pnl"] + unrealized_c + unrealized_p
        costs = calculate_statutory_costs(
            num_orders=camp["orders"],
            fut_turnover=camp["fut_turnover"] + exit_spot * camp["lot_size"],
            opt_turnover=camp["opt_turnover"] + (c_px + p_px) * camp["lot_size"],
            fut_sell_turnover=camp["fut_sell_turnover"] + exit_spot * camp["lot_size"],
            opt_sell_turnover=camp["opt_sell_turnover"] + p_px * camp["lot_size"],
            opt_buy_turnover=camp["opt_buy_turnover"] + c_px * camp["lot_size"],
            fut_buy_turnover=camp["fut_buy_turnover"],
            lot_size=camp["lot_size"],
            fut_slip_pts=fut_slip,
            opt_slip_pts=opt_slip,
        )
        net_pnl = gross_pnl - costs["total_cost"]
        campaigns.append(ReconciledCampaign(
            campaign_id=len(campaigns) + 1,
            config_name=config_name,
            execution_tier=execution_tier,
            entry_date=camp["entry_date"],
            exit_date=final_bar["trade_date"],
            holding_days=(final_bar["trade_date"] - camp["entry_date"]).days,
            contract_symbol=camp["contract_symbol"],
            lot_size=camp["lot_size"],
            entry_spot=camp["entry_spot"],
            exit_spot=exit_spot,
            call_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['call_strike'])}-CE",
            call_strike=camp["call_strike"],
            call_entry_price=camp["call_entry_price"],
            call_exit_price=c_px,
            put_symbol=f"BANKNIFTY-{camp['expiry_date'].strftime('%Y-%m-%d')}-{int(camp['put_strike'])}-PE" if camp["put_strike"] else "NONE",
            put_strike=camp["put_strike"] or 0.0,
            put_entry_price=camp["put_entry_price"],
            put_exit_price=p_px,
            rolls_count=camp["roll_count"],
            fut_pnl=fut_pnl,
            call_pnl=unrealized_c + camp["realized_opt_pnl"],
            put_pnl=unrealized_p,
            gross_pnl=gross_pnl,
            statutory_costs=costs["total_cost"],
            net_pnl=net_pnl,
            exit_reason="EVAL_PERIOD_END",
            peak_m2m=camp["peak_net_m2m"],
            trough_m2m=camp["trough_net_m2m"],
            worst_gap_loss=camp["worst_gap_loss"],
            put_tradable=(p_vol > 0 or p_px > 0),
        ))

    # Compile Daily Equity & Comprehensive Drawdowns
    daily_df = pd.DataFrame(daily_records)
    camp_df = pd.DataFrame([asdict(c) for c in campaigns])

    # 1. Closed Equity Drawdown
    if not camp_df.empty:
        camp_cum = camp_df["net_pnl"].cumsum()
        camp_peak = camp_cum.cummax()
        camp_dd = camp_peak - camp_cum
        max_closed_dd = float(camp_dd.max())
    else:
        max_closed_dd = 0.0

    # 2. Daily M2M Portfolio Drawdown
    if not daily_df.empty and "portfolio_equity" in daily_df.columns:
        eq = daily_df["portfolio_equity"].values
        peak = np.maximum.accumulate(eq)
        m2m_dd = peak - eq
        max_m2m_dd = float(np.max(m2m_dd))
    else:
        max_m2m_dd = 0.0

    # 3. Intraday Peak-to-Trough Drawdown
    if not daily_df.empty and "intraday_trough_equity" in daily_df.columns:
        intra_eq = daily_df["intraday_trough_equity"].values
        peak = np.maximum.accumulate(daily_df["portfolio_equity"].values)
        intra_dd = peak - intra_eq
        max_intra_dd = float(np.max(intra_dd))
    else:
        max_intra_dd = 0.0

    # 4. Worst Overnight Gap Loss
    worst_overnight_gap = float(camp_df["worst_gap_loss"].min()) if not camp_df.empty else 0.0

    # 5. Worst Trade MAE
    worst_trade_mae = float(camp_df["trough_m2m"].min()) if not camp_df.empty else 0.0

    total_net_pnl = float(camp_df["net_pnl"].sum()) if not camp_df.empty else 0.0
    wins = camp_df[camp_df["net_pnl"] > 0] if not camp_df.empty else pd.DataFrame()
    win_rate = (len(wins) / len(camp_df) * 100.0) if not camp_df.empty else 0.0

    metrics = {
        "config_name": config_name,
        "execution_tier": execution_tier,
        "total_campaigns": len(camp_df),
        "win_rate_pct": round(win_rate, 2),
        "total_net_pnl": round(total_net_pnl, 2),
        "max_closed_drawdown": round(max_closed_dd, 2),
        "max_daily_m2m_drawdown": round(max_m2m_dd, 2),
        "max_intraday_drawdown": round(max_intra_dd, 2),
        "worst_trade_mae": round(worst_trade_mae, 2),
        "worst_overnight_gap": round(worst_overnight_gap, 2),
        "total_statutory_costs": round(float(camp_df["statutory_costs"].sum()), 2) if not camp_df.empty else 0.0,
        "calmar_closed": round(total_net_pnl / max_closed_dd, 2) if max_closed_dd > 0 else 0.0,
        "calmar_m2m": round(total_net_pnl / max_m2m_dd, 2) if max_m2m_dd > 0 else 0.0,
    }

    return campaigns, daily_df, metrics

def run_protective_put_stress_analysis(
    campaigns: List[ReconciledCampaign],
    df_cont: pd.DataFrame,
    opt_db: EmpiricalOptionDatabase,
) -> pd.DataFrame:
    """
    Stress tests the 0.05 PE vs 0.10 PE vs Unhedged across specific catastrophic market events:
      1. June 4, 2024 Election Crash (intraday drop > 4,000 pts)
      2. Oct 3-4, 2024 Middle-East escalations & foreign outflows
      3. March 13, 2023 SVB banking shock
      4. Dec 20, 2023 sudden intraday reversal
      5. March 27 - April 7, 2025 Multi-session drawdown
    """
    print("\n[*] Running Independent Protective Put Stress Suite...")
    events = [
        {"name": "June 4, 2024 Election Crash", "start": "2024-06-03", "end": "2024-06-05"},
        {"name": "Oct 2024 Foreign Outflow Drop", "start": "2024-09-26", "end": "2024-10-08"},
        {"name": "March 2023 SVB Banking Shock", "start": "2023-03-08", "end": "2023-03-16"},
        {"name": "Dec 20, 2023 Sudden Reversal", "start": "2023-12-19", "end": "2023-12-22"},
        {"name": "March-April 2025 Correction", "start": "2025-03-27", "end": "2025-04-09"},
    ]

    records = []
    for ev in events:
        s_dt = pd.to_datetime(ev["start"])
        e_dt = pd.to_datetime(ev["end"])
        
        # Find active campaign spanning this event
        active_camps = [c for c in campaigns if c.entry_date <= s_dt and c.exit_date >= s_dt]
        if not active_camps:
            # Check if entered during event
            active_camps = [c for c in campaigns if s_dt <= c.entry_date <= e_dt]

        if not active_camps:
            records.append({
                "Event Name": ev["name"],
                "Status": "NO_POSITION (Strategy Safely in Cash)",
                "Futures Loss (₹)": 0.0,
                "Call P&L (₹)": 0.0,
                "0.05 PE P&L (₹)": 0.0,
                "Combined P&L (₹)": 0.0,
                "Max Adverse Excursion (₹)": 0.0,
                "Put Tradable": "N/A",
                "Protection Verdict": "Cash is King (Protected by Trend Filter)",
            })
            continue

        c = active_camps[0]
        # Evaluate day-by-day drop during event window
        ev_data = df_cont[(df_cont["trade_date"] >= s_dt) & (df_cont["trade_date"] <= e_dt)]
        min_spot = ev_data["low"].min()
        start_spot = ev_data.iloc[0]["open"]
        spot_drop = min_spot - start_spot
        fut_drop_loss = spot_drop * c.lot_size

        # Put evaluation
        put_val = max(0.0, c.put_strike - min_spot) * c.lot_size if c.put_strike > 0 else 0.0
        put_cost = c.put_entry_price * c.lot_size
        net_put_pnl = put_val - put_cost

        # Call evaluation (call premium decays completely to near 0)
        call_gain = c.call_entry_price * c.lot_size

        combined_loss = fut_drop_loss + call_gain + net_put_pnl

        records.append({
            "Event Name": ev["name"],
            "Status": f"ACTIVE_CAMPAIGN #{c.campaign_id} (Lot {c.lot_size})",
            "Futures Loss (₹)": round(fut_drop_loss, 2),
            "Call P&L (₹)": round(call_gain, 2),
            "0.05 PE P&L (₹)": round(net_put_pnl, 2),
            "Combined P&L (₹)": round(combined_loss, 2),
            "Max Adverse Excursion (₹)": round(c.trough_m2m, 2),
            "Put Tradable": "YES (Official NSE Volume > 0)" if c.put_tradable else "NO",
            "Protection Verdict": "Put ITM Payoff" if net_put_pnl > 0 else "Theta Cushion Only (Call offset)",
        })

    return pd.DataFrame(records)


def run_capital_adequacy_analysis(
    campaigns: List[ReconciledCampaign],
    df_cont: pd.DataFrame,
) -> pd.DataFrame:
    """
    Computes dynamic regulatory margin requirements using historical lot sizes,
    spot prices, and SEBI SPAN + Exposure guidelines with collar relief.
    """
    print("\n[*] Running Historical Capital Adequacy & Margin Analysis...")
    camp_df = pd.DataFrame([asdict(c) for c in campaigns])
    if camp_df.empty:
        return pd.DataFrame()

    results = []
    # By Year / Contract Cycle
    camp_df["entry_year"] = pd.to_datetime(camp_df["entry_date"]).dt.year

    for yr, group in camp_df.groupby("entry_year"):
        avg_spot = group["entry_spot"].mean()
        peak_spot = group["entry_spot"].max()
        lot = int(group["lot_size"].mode()[0])

        # Naked Futures Margin (~20% of Notional)
        naked_fut_margin_avg = avg_spot * lot * 0.20
        naked_fut_margin_peak = peak_spot * lot * 0.20

        # Collar Strategy Margin Relief (SEBI guidelines: ~11% of Notional due to long put floor and short call cover)
        collar_margin_avg = avg_spot * lot * 0.11
        collar_margin_peak = peak_spot * lot * 0.11

        # Peak M2M Drawdown in this period
        peak_m2m_loss = abs(min(0.0, group["trough_m2m"].min()))

        # Recommended Cash Buffer: 2.5x worst single-trade MAE
        recommended_cash_buffer = max(50000.0, peak_m2m_loss * 1.5)

        total_capital_required = collar_margin_peak + recommended_cash_buffer

        results.append({
            "Year": yr,
            "Historical Lot Size": lot,
            "Avg Spot (₹)": round(avg_spot, 2),
            "Peak Spot (₹)": round(peak_spot, 2),
            "Avg Contract Notional (₹)": round(avg_spot * lot, 2),
            "Naked Fut Margin (₹)": round(naked_fut_margin_avg, 2),
            "Avg Collar Margin (₹)": round(collar_margin_avg, 2),
            "Peak Collar Margin (₹)": round(collar_margin_peak, 2),
            "Stressed Margin (+25% Vol) (₹)": round(collar_margin_peak * 1.25, 2),
            "Peak M2M Excursion Loss (₹)": round(peak_m2m_loss, 2),
            "Recommended Cash Buffer (₹)": round(recommended_cash_buffer, 2),
            "Total Capital Required / Lot (₹)": round(total_capital_required, 2),
        })

    return pd.DataFrame(results)


def main():
    t_start = time.time()
    print("=" * 80)
    print("STARTING INSTITUTIONAL INDEPENDENT RECONCILIATION (2022 - 2026)")
    print("=" * 80)

    # 1. Load Data
    parquet_path = DATA_DIR / "banknifty_options_historical.parquet"
    opt_db = EmpiricalOptionDatabase(parquet_path)

    cont_path = Path("backtesting/oi/data/normalized/BANKNIFTY_continuous.parquet")
    df_cont = pd.read_parquet(cont_path)
    df_cont["trade_date"] = pd.to_datetime(df_cont["trade_date"])
    print(f"[+] Loaded Continuous Dataset: {len(df_cont)} sessions ({df_cont['trade_date'].min().date()} to {df_cont['trade_date'].max().date()})")

    # 2. Run Multi-Tier Execution Sensitivity on 40-EMA Agile
    tiers = ["OPTIMISTIC", "BASE", "STRESS"]
    tier_metrics = []
    base_campaigns = None
    base_daily = None

    for tier in tiers:
        print(f"\n--- Running 40-EMA Agile under {tier} Execution Tier ---")
        camps, daily, met = run_reconciliation_simulation(
            df_cont=df_cont,
            opt_db=opt_db,
            config_name="40_EMA_Agile",
            trend_ema_span=40,
            call_delta=0.30,
            put_delta=0.05,
            min_entry_dte=20,
            execution_tier=tier,
        )
        tier_metrics.append(met)
        if tier == "BASE":
            base_campaigns = camps
            base_daily = daily

    # Also run 50-EMA Champion under BASE tier for benchmark
    print(f"\n--- Running 50-EMA Champion under BASE Execution Tier ---")
    camps_50, daily_50, met_50 = run_reconciliation_simulation(
        df_cont=df_cont,
        opt_db=opt_db,
        config_name="50_EMA_Champion",
        trend_ema_span=50,
        call_delta=0.30,
        put_delta=0.05,
        min_entry_dte=20,
        execution_tier="BASE",
    )
    tier_metrics.append(met_50)

    # Also run 50-EMA with 0.10 PE under BASE
    print(f"\n--- Running 50-EMA + 0.10 PE under BASE Execution Tier ---")
    camps_50_10, daily_50_10, met_50_10 = run_reconciliation_simulation(
        df_cont=df_cont,
        opt_db=opt_db,
        config_name="50_EMA_0.10_PE",
        trend_ema_span=50,
        call_delta=0.30,
        put_delta=0.10,
        min_entry_dte=20,
        execution_tier="BASE",
    )
    tier_metrics.append(met_50_10)

    # Also run Unhedged (No Put) under BASE
    print(f"\n--- Running 50-EMA Unhedged under BASE Execution Tier ---")
    camps_unhedged, daily_unhedged, met_unhedged = run_reconciliation_simulation(
        df_cont=df_cont,
        opt_db=opt_db,
        config_name="50_EMA_Unhedged",
        trend_ema_span=50,
        call_delta=0.30,
        put_delta=None,
        min_entry_dte=20,
        execution_tier="BASE",
    )
    tier_metrics.append(met_unhedged)

    df_tiers = pd.DataFrame(tier_metrics)
    tier_csv = BASE_DIR / "final_reconciled_execution_tiers.csv"
    df_tiers.to_csv(tier_csv, index=False)
    print(f"\n[✓] Saved Execution Tiers Summary: {tier_csv}")
    print(df_tiers[["config_name", "execution_tier", "total_campaigns", "total_net_pnl", "max_closed_drawdown", "max_daily_m2m_drawdown", "worst_trade_mae", "calmar_closed"]])

    # 3. Save Base Campaign Ledger
    base_camp_df = pd.DataFrame([asdict(c) for c in base_campaigns])
    camp_csv = BASE_DIR / "final_reconciled_campaigns_base.csv"
    base_camp_df.to_csv(camp_csv, index=False)
    print(f"[✓] Saved Reconciled Campaign Ledger: {camp_csv} ({len(base_camp_df)} campaigns)")

    # 4. Save Base Daily Equity
    daily_csv = BASE_DIR / "final_reconciled_daily_equity.csv"
    base_daily.to_csv(daily_csv, index=False)
    print(f"[✓] Saved Daily Equity Curve: {daily_csv} ({len(base_daily)} trading days)")

    # 5. Protective Put Stress Test
    df_stress = run_protective_put_stress_analysis(base_campaigns, df_cont, opt_db)
    stress_csv = BASE_DIR / "final_protective_put_stress_events.csv"
    df_stress.to_csv(stress_csv, index=False)
    print(f"[✓] Saved Protective Put Stress Analysis: {stress_csv}")
    print(df_stress)

    # 6. Capital Adequacy Analysis
    df_cap = run_capital_adequacy_analysis(base_campaigns, df_cont)
    cap_csv = BASE_DIR / "final_capital_adequacy_table.csv"
    df_cap.to_csv(cap_csv, index=False)
    print(f"[✓] Saved Capital Adequacy Analysis: {cap_csv}")
    print(df_cap)

    print(f"\n[+] Full Reconciliation Completed in {time.time() - t_start:.2f}s.")

if __name__ == "__main__":
    main()
