#!/usr/bin/env python3
"""
================================================================================
BANKNIFTY Rolling Defensive Collar & Covered Call Validated Digital Twin
Location: backtesting/banknifty_covered_call/banknifty_covered_call_validated.py
================================================================================
Mirror of banknifty_covered_call.py providing exact class parity and export
interfaces for tests and validation scripts.
"""

from banknifty_covered_call import (
    BankNiftyCoveredCallValidatedEngine,
    BankNiftyCoveredCallEngine,
    calculate_bs_delta,
    calculate_bs_put_delta,
    calculate_bs_call_price,
    calculate_bs_put_price,
    send_telegram_alert,
    get_current_ist,
    is_market_hours,
    DEFAULT_LOT_SIZE,
    DEFAULT_SIGMA,
    DEFAULT_STRIKE_STEP,
    DEFAULT_MIN_ENTRY_DTE,
    DEFAULT_ROLL_DTE,
    DEFAULT_FUT_STOP_PCT,
    DEFAULT_MAX_M2M_CAP,
    DEFAULT_PROFIT_TARGET_COST_BUFFER,
    main,
)

__all__ = [
    "BankNiftyCoveredCallValidatedEngine",
    "BankNiftyCoveredCallEngine",
    "calculate_bs_delta",
    "calculate_bs_put_delta",
    "calculate_bs_call_price",
    "calculate_bs_put_price",
    "send_telegram_alert",
    "get_current_ist",
    "is_market_hours",
    "DEFAULT_LOT_SIZE",
    "DEFAULT_SIGMA",
    "DEFAULT_STRIKE_STEP",
    "DEFAULT_MIN_ENTRY_DTE",
    "DEFAULT_ROLL_DTE",
    "DEFAULT_FUT_STOP_PCT",
    "DEFAULT_MAX_M2M_CAP",
    "DEFAULT_PROFIT_TARGET_COST_BUFFER",
    "main",
]

if __name__ == "__main__":
    main()
