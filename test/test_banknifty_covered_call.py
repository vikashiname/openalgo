#!/usr/bin/env python3
"""
Unit Test Suite for BANKNIFTY Covered Call Strategy
Location: test/test_banknifty_covered_call.py
Imports and runs the comprehensive pre-deployment validation suite.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

BACKTEST_DIR = PROJECT_ROOT / "backtesting" / "banknifty_covered_call"
if str(BACKTEST_DIR) not in sys.path:
    sys.path.insert(0, str(BACKTEST_DIR))

from test_futures_risk_control import TestBankNiftyFuturesRiskControl
from test_pre_deployment_validation import TestBankNiftyPreDeploymentValidation
from test_hardening_failure_injection import TestBankNiftyHardeningFailureInjection
from test_always_in_sync_reconciliation import TestBankNiftyAlwaysInSyncReconciliation
from test_rolling_defensive_collar import TestBankNiftyRollingDefensiveCollar

if __name__ == "__main__":
    import unittest
    unittest.main()
