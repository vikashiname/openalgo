"""
test_banknifty_paper_execution_adapter.py

Unit tests for isolated paper execution adapter and multi-portfolio runner.
"""

import unittest
import json
import tempfile
from pathlib import Path

from strategies.paper_trading.banknifty_paper_execution_adapter import (
    PaperExecutionAdapter,
    PaperPortfolio,
    CandidateConfig,
    MultiCandidatePaperRunner,
)


class TestPaperExecutionAdapter(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.telemetry_path = Path(self.temp_dir.name) / "test_telemetry.jsonl"
        self.adapter = PaperExecutionAdapter(self.telemetry_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_order_fill_and_slippage(self):
        # Futures Buy
        order = self.adapter.execute_order("PORT_A", "BANKNIFTY-FUT", "BUY", 30, 58000.0, "LONG_FUTURE")
        self.assertEqual(order.status, "FILLED")
        self.assertEqual(order.fill_price, 58002.0)  # +2 pts slippage
        self.assertEqual(order.slippage_pts, 2.0)

        # Call Sell (penalty + slippage)
        order_call = self.adapter.execute_order("PORT_A", "BANKNIFTY-CE", "SELL", 30, 400.0, "SHORT_CALL")
        self.assertEqual(order_call.status, "FILLED")
        self.assertTrue(order_call.fill_price < 400.0)

    def test_atomic_rollback_on_failed_call(self):
        config = CandidateConfig("PORT_TEST", "Test Candidate", 40, 0.20, 0.05)
        portfolio = PaperPortfolio(config, self.adapter)

        # Simulate call order rejection by temporarily monkey-patching execute_order
        original_exec = self.adapter.execute_order

        def failing_exec(port_id, symbol, action, qty, ltp, leg_type, **kwargs):
            if leg_type == "SHORT_CALL":
                return original_exec(port_id, symbol, action, qty, ltp, leg_type, simulate_failure=True)
            return original_exec(port_id, symbol, action, qty, ltp, leg_type, **kwargs)

        self.adapter.execute_order = failing_exec

        success = portfolio.execute_pending_entry(
            signal_timestamp="2026-11-30T15:30:00",
            signal_close=58000.0,
            fut_symbol="BANKNIFTY-FUT",
            fut_ltp=58000.0,
            call_symbol="BANKNIFTY-CE",
            call_strike=59000.0,
            call_ltp=400.0,
            put_symbol="BANKNIFTY-PE",
            put_strike=55000.0,
            put_ltp=50.0,
            lot_size=30,
            expiry_date="2026-12-31",
        )

        self.assertFalse(success)
        self.assertFalse(portfolio.in_position)
        # Check that unwind order was sent
        unwind_orders = [o for o in self.adapter.orders.values() if o.action == "SELL" and o.symbol == "BANKNIFTY-FUT"]
        self.assertTrue(len(unwind_orders) >= 1)

    def test_telemetry_schema_compliance(self):
        config = CandidateConfig("PORT_TEST", "Test Candidate", 40, 0.20, 0.05)
        portfolio = PaperPortfolio(config, self.adapter)

        success = portfolio.execute_pending_entry(
            signal_timestamp="2026-11-30T15:30:00",
            signal_close=58000.0,
            fut_symbol="BANKNIFTY-FUT",
            fut_ltp=58000.0,
            call_symbol="BANKNIFTY-CE",
            call_strike=59000.0,
            call_ltp=400.0,
            put_symbol="BANKNIFTY-PE",
            put_strike=55000.0,
            put_ltp=50.0,
            lot_size=30,
            expiry_date="2026-12-31",
        )
        self.assertTrue(success)
        self.assertTrue(self.telemetry_path.exists())

        with open(self.telemetry_path) as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])

        required_fields = [
            "signal_timestamp",
            "signal_candle_close",
            "order_submit_timestamp",
            "expected_exec_price",
            "actual_fill_price",
            "futures_slippage",
            "ce_slippage",
            "pe_slippage",
            "order_status",
            "rejection_reason",
            "position_quantity",
            "combined_portfolio_mtm",
            "margin_utilization",
            "max_adverse_excursion",
            "exit_reason",
        ]
        for fld in required_fields:
            self.assertIn(fld, record)

    def test_multi_candidate_runner_isolation(self):
        runner = MultiCandidatePaperRunner(self.telemetry_path)
        self.assertEqual(len(runner.portfolios), 3)

        # Trigger entry only on Candidate A
        p_a = runner.portfolios["CANDIDATE_A"]
        p_b = runner.portfolios["CANDIDATE_B"]
        p_c = runner.portfolios["CANDIDATE_C"]

        p_a.execute_pending_entry(
            signal_timestamp="2026-11-30T15:30:00",
            signal_close=58000.0,
            fut_symbol="BANKNIFTY-FUT",
            fut_ltp=58000.0,
            call_symbol="BANKNIFTY-CE-A",
            call_strike=59200.0,
            call_ltp=250.0,
            put_symbol="BANKNIFTY-PE-A",
            put_strike=55000.0,
            put_ltp=40.0,
            lot_size=30,
            expiry_date="2026-12-31",
        )

        self.assertTrue(p_a.in_position)
        self.assertFalse(p_b.in_position)
        self.assertFalse(p_c.in_position)


if __name__ == "__main__":
    unittest.main()
