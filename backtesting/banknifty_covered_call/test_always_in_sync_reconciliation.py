#!/usr/bin/env python3
"""
================================================================================
Test Suite: Always-In-Sync Closed-Loop Reconciliation for BANKNIFTY
Location: backtesting/banknifty_covered_call/test_always_in_sync_reconciliation.py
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

from banknifty_covered_call_validated import BankNiftyCoveredCallValidatedEngine


class TestBankNiftyAlwaysInSyncReconciliation(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.test_dir.name) / "test_sync_state.json"
        self.mock_client = MagicMock()
        self.engine = BankNiftyCoveredCallValidatedEngine(
            host="http://mock-openalgo:5000",
            api_key="mock_api_key",
            mode="ANALYZE",
            state_file=self.state_file,
            client=self.mock_client,
            lot_size=30,
        )

    def tearDown(self):
        self.test_dir.cleanup()

    def test_01_manual_ui_closure_syncs_to_flat(self):
        """When user manually exits both legs via UI, strategy detects flat broker and syncs state."""
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTY27NOV26FUT",
            "call_symbol": "BANKNIFTY27NOV2652000CE",
            "quantity": 30,
        }
        self.mock_client.orderbook.return_value = {"status": "success", "data": {"orders": []}}
        self.mock_client.positionbook.return_value = {"status": "success", "data": []}

        safe, msg, _ = self.engine.reconcile_broker_positions()
        self.assertTrue(safe)
        self.assertIsNone(self.engine.state["active_position"])
        self.assertEqual(len(self.engine.state["trade_log"]), 1)
        self.assertEqual(self.engine.state["trade_log"][0]["exit_reason"], "MANUAL_UI_EXIT")

    def test_02_naked_futures_mismatch_fails_closed(self):
        """If strategy expects covered call, but Call is missing on broker -> Mismatch Fail Closed."""
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTY27NOV26FUT",
            "call_symbol": "BANKNIFTY27NOV2652000CE",
            "quantity": 30,
        }
        self.mock_client.orderbook.return_value = {"status": "success", "data": {"orders": []}}
        self.mock_client.positionbook.return_value = {
            "status": "success",
            "data": [
                {"symbol": "BANKNIFTY27NOV26FUT", "exchange": "NFO", "quantity": 30}
            ],
        }

        safe, msg, _ = self.engine.reconcile_broker_positions()
        self.assertFalse(safe)
        self.assertIn("call leg mismatch", msg.lower())


if __name__ == "__main__":
    unittest.main()
