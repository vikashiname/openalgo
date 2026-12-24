#!/usr/bin/env python3
"""
================================================================================
Test Suite: Failure-Injection & Hardening Scenarios for BANKNIFTY Covered Call
Location: backtesting/banknifty_covered_call/test_hardening_failure_injection.py
================================================================================
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

CURRENT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CURRENT_DIR))

from banknifty_covered_call_validated import (
    BankNiftyCoveredCallValidatedEngine,
    DEFAULT_PROFIT_TARGET_COST_BUFFER,
)


class TestBankNiftyHardeningFailureInjection(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.test_dir.name) / "test_hardening_state.json"
        self.mock_client = MagicMock()
        self.engine = BankNiftyCoveredCallValidatedEngine(
            host="http://mock-openalgo:5000",
            api_key="mock_api_key",
            mode="ANALYZE",
            state_file=self.state_file,
            client=self.mock_client,
            profit_target_cost_buffer=1500.0,
            fut_stoploss_pct=0.025,
            max_m2m_loss_cap=30000.0,
            lot_size=30,
        )

    def tearDown(self):
        self.test_dir.cleanup()

    def test_01_repeated_entry_while_position_active(self):
        """execute_entry must immediately reject if position already active in state."""
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTY27NOV26FUT",
            "call_symbol": "BANKNIFTY27NOV2652000CE",
            "quantity": 30,
        }
        res = self.engine.execute_entry(
            {"symbol": "BANKNIFTY27NOV26FUT", "lotsize": 30, "ltp": 50000.0},
            {"symbol": "BANKNIFTY27NOV2652000CE", "lot_size": 30, "strike": 52000.0, "ltp": 250.0},
        )
        self.assertFalse(res)
        self.assertEqual(self.mock_client.placeorder.call_count, 0)

    def test_02_broker_api_failure_fails_closed(self):
        """Broker API returning exception or non-200 causes fail-closed safe rejection."""
        self.mock_client.positionbook.side_effect = Exception("Connection Reset by Peer")
        safe, msg, _ = self.engine.reconcile_broker_positions()
        self.assertFalse(safe)
        self.assertIn("fail closed", msg.lower())

    def test_03_order_fill_timeout_returns_failure(self):
        """verify_order_fill returns False when order remains pending."""
        self.mock_client.orderstatus.return_value = {
            "status": "success",
            "data": {"order_status": "open", "filled_quantity": 0},
        }
        filled, avg_p, qty = self.engine.verify_order_fill("ORD_PENDING", max_retries=2, retry_delay=0.01)
        self.assertFalse(filled)
        self.assertEqual(qty, 0)


if __name__ == "__main__":
    unittest.main()
