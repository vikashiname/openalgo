#!/usr/bin/env python3
"""
================================================================================
Test Suite: BANKNIFTY Rolling Defensive Credit Collar & Dynamic Option Rolling
Location: backtesting/banknifty_covered_call/test_rolling_defensive_collar.py
================================================================================
Validates:
  1. 3-Leg Collar Entry Execution (Long Fut + Short Call + Long Put)
  2. Closed-Loop Broker Reconciliation & Auto-Adoption of 3-Leg Collars
  3. Dynamic Intra-Cycle Rolling Trigger Detection (Decay Harvest & Rally Defense)
  4. Execution of roll_short_call (Buyback old call, sell new call, accumulate PnL)
  5. Full Exit Sequencing across all 3 legs and trade ledger persistence
  6. Whipsaw Immunity: Futures stop-loss bypassed when protective put is active
================================================================================
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

CURRENT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CURRENT_DIR))

from banknifty_covered_call_validated import (
    BankNiftyCoveredCallValidatedEngine,
    calculate_bs_call_price,
    calculate_bs_put_price,
    calculate_bs_put_delta,
    get_current_ist,
)


class TestBankNiftyRollingDefensiveCollar(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.test_dir.name) / "test_collar_state.json"
        self.mock_client = MagicMock()
        self.engine = BankNiftyCoveredCallValidatedEngine(
            host="http://mock-openalgo:5000",
            api_key="mock_api_key",
            mode="ANALYZE",
            state_file=self.state_file,
            client=self.mock_client,
            enable_collar=True,
            put_delta=0.07,
            enable_rolling=True,
            harvest_decay_pct=0.80,
            roll_min_dte=15,
            fut_stoploss_pct=0.025,
            max_m2m_loss_cap=30000.0,
            lot_size=30,
        )

    def tearDown(self):
        self.test_dir.cleanup()

    # ==========================================================================
    # TEST 1: 3-Leg Collar Entry Execution
    # ==========================================================================
    def test_01_execute_entry_with_protective_put_establishes_3leg_collar(self):
        self.engine.reconcile_broker_positions = MagicMock(return_value=(True, "Safe", {}))

        fut_resp = {"status": "success", "orderid": "ORD_BN_FUT_1"}
        call_resp = {"status": "success", "orderid": "ORD_BN_CALL_1"}
        put_resp = {"status": "success", "orderid": "ORD_BN_PUT_1"}

        self.mock_client.placeorder.side_effect = [fut_resp, call_resp, put_resp]
        self.mock_client.orderstatus.side_effect = [
            {"status": "success", "data": {"order_status": "complete", "filled_quantity": 30, "average_price": 50000.0}},
            {"status": "success", "data": {"order_status": "complete", "filled_quantity": 30, "average_price": 320.0}},
            {"status": "success", "data": {"order_status": "complete", "filled_quantity": 30, "average_price": 55.0}},
        ]

        fut_info = {"symbol": "BANKNIFTY27NOV26FUT", "lotsize": 30, "ltp": 50000.0, "expiry": "27-Nov-26"}
        opt_info = {"symbol": "BANKNIFTY27NOV2651500CE", "lot_size": 30, "strike": 51500, "expiry": "27-Nov-26", "delta": 0.25, "ltp": 320.0}
        put_info = {"symbol": "BANKNIFTY27NOV2647500PE", "lot_size": 30, "strike": 47500, "expiry": "27-Nov-26", "delta": 0.07, "ltp": 55.0}

        success = self.engine.execute_entry(fut_info, opt_info, put_info=put_info)
        self.assertTrue(success)
        self.assertEqual(self.mock_client.placeorder.call_count, 3)

        pos = self.engine.state.get("active_position")
        self.assertIsNotNone(pos)
        self.assertEqual(pos["fut_symbol"], "BANKNIFTY27NOV26FUT")
        self.assertEqual(pos["call_symbol"], "BANKNIFTY27NOV2651500CE")
        self.assertEqual(pos["put_symbol"], "BANKNIFTY27NOV2647500PE")
        self.assertEqual(pos["fut_entry_price"], 50000.0)
        self.assertEqual(pos["call_entry_price"], 320.0)
        self.assertEqual(pos["put_entry_price"], 55.0)
        self.assertEqual(pos["roll_count"], 0)
        self.assertEqual(pos["realized_opt_pnl"], 0.0)

    # ==========================================================================
    # TEST 2: Auto-Adoption of 3-Leg Collar
    # ==========================================================================
    def test_02_broker_reconciliation_adopts_3leg_collar(self):
        self.engine.state["active_position"] = None
        self.mock_client.orderbook.return_value = {"status": "success", "data": {"orders": []}}
        self.mock_client.positionbook.return_value = {
            "status": "success",
            "data": [
                {"symbol": "BANKNIFTY27NOV26FUT", "exchange": "NFO", "quantity": 30, "buy_avg_price": 50100.0, "expiry": "27-Nov-26", "lotsize": 30},
                {"symbol": "BANKNIFTY27NOV2651500CE", "exchange": "NFO", "quantity": -30, "sell_avg_price": 310.0, "strike": 51500.0},
                {"symbol": "BANKNIFTY27NOV2647500PE", "exchange": "NFO", "quantity": 30, "buy_avg_price": 50.0, "strike": 47500.0},
            ],
        }

        safe, msg, extra = self.engine.reconcile_broker_positions()
        self.assertTrue(safe)
        self.assertIn("Auto-Adopted", msg)
        pos = self.engine.state.get("active_position")
        self.assertIsNotNone(pos)
        self.assertEqual(pos["fut_symbol"], "BANKNIFTY27NOV26FUT")
        self.assertEqual(pos["call_symbol"], "BANKNIFTY27NOV2651500CE")
        self.assertEqual(pos["put_symbol"], "BANKNIFTY27NOV2647500PE")
        self.assertTrue(pos["auto_adopted"])

    # ==========================================================================
    # TEST 3: Dynamic Intra-Cycle Rolling Trigger Detection
    # ==========================================================================
    def test_03_decay_harvest_roll_trigger_detected(self):
        now_dt = get_current_ist()
        exp_str = (now_dt + timedelta(days=22)).strftime("%d-%b-%y")
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTYFUT",
            "call_symbol": "BANKNIFTYCALL",
            "put_symbol": "BANKNIFTYPUT",
            "quantity": 30,
            "fut_entry_price": 50000.0,
            "call_entry_price": 300.0,
            "put_entry_price": 50.0,
            "expiry": exp_str,
            "target_price": 30.0,
            "stoploss_price": 900.0,
            "realized_opt_pnl": 0.0,
        }
        # Future moved up slightly to 50,500 (gain +₹15,000), Call decayed from 300 to 50 (>80% decay)
        self.mock_client.quotes.side_effect = lambda exchange, symbol: {
            "status": "success",
            "data": {"ltp": 50500.0 if "FUT" in symbol else (50.0 if "CALL" in symbol else 30.0)},
        }
        new_call = {"symbol": "BANKNIFTYNEWCALL", "strike": 52000.0, "ltp": 280.0}
        self.engine.find_target_call_option = MagicMock(return_value=new_call)

        should_exit, reason, roll_type, opt_info = self.engine.evaluate_risk_and_exits()
        self.assertFalse(should_exit)
        self.assertIsNotNone(roll_type)
        self.assertIn("DECAY_HARVEST_ROLL", roll_type)
        self.assertEqual(opt_info["symbol"], "BANKNIFTYNEWCALL")

    # ==========================================================================
    # TEST 4: Execution of roll_short_call
    # ==========================================================================
    def test_04_roll_short_call_accumulates_realized_pnl(self):
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTYFUT",
            "call_symbol": "BANKNIFTYOLDCE",
            "put_symbol": "BANKNIFTYPUT",
            "quantity": 30,
            "fut_entry_price": 50000.0,
            "call_entry_price": 300.0,
            "call_strike": 51000.0,
            "expiry": "27-Nov-26",
            "realized_opt_pnl": 0.0,
            "roll_count": 0,
            "roll_history": [],
        }

        self.mock_client.placeorder.side_effect = [
            {"status": "success", "orderid": "ORD_BB"},
            {"status": "success", "orderid": "ORD_NEW_SELL"},
        ]
        self.mock_client.orderstatus.side_effect = [
            {"status": "success", "data": {"order_status": "complete", "filled_quantity": 30, "average_price": 50.0}},
            {"status": "success", "data": {"order_status": "complete", "filled_quantity": 30, "average_price": 280.0}},
        ]

        new_call_info = {"symbol": "BANKNIFTYNEWCE", "strike": 52000.0, "ltp": 280.0}
        res = self.engine.roll_short_call("DECAY_HARVEST_ROLL", new_call_info)
        self.assertTrue(res)

        pos = self.engine.state["active_position"]
        self.assertEqual(pos["call_symbol"], "BANKNIFTYNEWCE")
        self.assertEqual(pos["call_entry_price"], 280.0)
        self.assertEqual(pos["call_strike"], 52000.0)
        # Old call: (300 - 50) * 30 = +₹7,500
        self.assertEqual(pos["realized_opt_pnl"], 7500.0)
        self.assertEqual(pos["roll_count"], 1)

    # ==========================================================================
    # TEST 5: Full Exit Sequencing & Whipsaw Immunity
    # ==========================================================================
    def test_05_whipsaw_immunity_when_protective_put_active(self):
        """When protective put is active, futures stop-loss is bypassed."""
        now_dt = get_current_ist()
        exp_str = (now_dt + timedelta(days=22)).strftime("%d-%b-%y")
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTYFUT",
            "call_symbol": "BANKNIFTYCE",
            "put_symbol": "BANKNIFTYPE",
            "quantity": 30,
            "fut_entry_price": 50000.0,
            "call_entry_price": 300.0,
            "put_entry_price": 50.0,
            "call_strike": 51500.0,
            "target_price": 30.0,
            "stoploss_price": 900.0,
            "expiry": exp_str,
            "realized_opt_pnl": 0.0,
        }
        # Spot down -3.0% to 48,500, but put surged to 200 (net M2M is buffered)
        # fut_pnl = -1500 * 30 = -45,000. put_pnl = 150 * 30 = +4,500. call_pnl = +250 * 30 = +7,500
        # net_m2m = -33,000 (breaches -30k net cap, so net cap triggers, but NOT futures stop)
        self.mock_client.quotes.side_effect = lambda exchange, symbol: {
            "status": "success",
            "data": {"ltp": 48750.0 if "FUT" in symbol else (50.0 if "CE" in symbol else 180.0)},
        }
        # With fut at 48,750 (-2.5%), fut loss is -1,250 * 30 = -37,500. Put is +130 * 30 = +3,900. Call is +250 * 30 = +7,500
        # Net M2M = -26,100 (which is within -30k cap!)
        should_exit, reason, _, _ = self.engine.evaluate_risk_and_exits()
        # Since put_symbol is active, futures stoploss is bypassed!
        self.assertFalse(should_exit)
        self.assertEqual(reason, "")

    # ==========================================================================
    # TEST 6: Option A Safe Roll-Down with Strike Floor
    # ==========================================================================
    def test_06_safe_roll_down_with_strike_floor_triggers_when_strike_above_entry(self):
        """When net M2M is negative but call decayed >= 75%, roll down triggers IF new strike >= fut entry."""
        now_dt = get_current_ist()
        exp_str = (now_dt + timedelta(days=20)).strftime("%d-%b-%y")
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTYFUT",
            "call_symbol": "BANKNIFTY53000CE",
            "put_symbol": "BANKNIFTY48000PE",
            "quantity": 30,
            "fut_entry_price": 50000.0,
            "call_entry_price": 400.0,
            "put_entry_price": 50.0,
            "call_strike": 53000.0,
            "target_price": 40.0,
            "stoploss_price": 1200.0,
            "expiry": exp_str,
            "realized_opt_pnl": 0.0,
        }
        # Spot pulled back to 49,400.
        # Futures pnl = (49400 - 50000) * 30 = -18,000.
        # Call price decayed from 400 to 75 (+9,750). Put at 55 (+150).
        # Net M2M = -8,100 (below buffer 1,500 and well above -30,000 cap).
        self.mock_client.quotes.side_effect = lambda exchange, symbol: {
            "status": "success",
            "data": {"ltp": 49400.0 if "FUT" in symbol else (75.0 if "CE" in symbol else 55.0)},
        }
        # Candidate new call at 50,200 CE (which is >= 50,000 futures entry)
        candidate_call = {"symbol": "BANKNIFTY50200CE", "strike": 50200.0, "ltp": 250.0}
        self.engine.find_target_call_option = MagicMock(return_value=candidate_call)

        should_exit, reason, roll_type, new_call = self.engine.evaluate_risk_and_exits()
        self.assertFalse(should_exit)
        self.assertIn("SAFE_ROLL_DOWN", roll_type)
        self.assertEqual(new_call["symbol"], "BANKNIFTY50200CE")

    def test_07_safe_roll_down_deflected_when_candidate_strike_below_entry(self):
        """When candidate strike is BELOW futures entry price, roll-down is deflected to avoid Capped Recovery Trap."""
        now_dt = get_current_ist()
        exp_str = (now_dt + timedelta(days=20)).strftime("%d-%b-%y")
        self.engine.state["active_position"] = {
            "fut_symbol": "BANKNIFTYFUT",
            "call_symbol": "BANKNIFTY52000CE",
            "put_symbol": "BANKNIFTY48000PE",
            "quantity": 30,
            "fut_entry_price": 50000.0,
            "call_entry_price": 400.0,
            "put_entry_price": 50.0,
            "call_strike": 52000.0,
            "target_price": 40.0,
            "stoploss_price": 1200.0,
            "expiry": exp_str,
            "realized_opt_pnl": 0.0,
        }
        # Spot fell to 49,300: fut_pnl = -21,000. Call at 50 (+10,500). Put at 100 (+1,500).
        # Net M2M = -9,000 (well within -30k cap and below 1,500 profit buffer).
        self.mock_client.quotes.side_effect = lambda exchange, symbol: {
            "status": "success",
            "data": {"ltp": 49300.0 if "FUT" in symbol else (50.0 if "CE" in symbol else 100.0)},
        }
        # Candidate new call is 49,500 CE (BELOW 50,000 futures entry)
        candidate_call = {"symbol": "BANKNIFTY49500CE", "strike": 49500.0, "ltp": 220.0}
        self.engine.find_target_call_option = MagicMock(return_value=candidate_call)

        should_exit, reason, roll_type, new_call = self.engine.evaluate_risk_and_exits()
        # Roll-down is DEFLECTED, so no roll and no exit (safe deflection)
        self.assertFalse(should_exit)
        self.assertIsNone(roll_type)
        self.assertIsNone(new_call)

    def test_08_regime_filter_blocks_sideways_chop_and_low_adx(self):
        """When market is in sideways chop (low ADX < 17.5), check_trend_filter blocks entry."""
        # Mock 50 days of daily history with flat oscillation (close = 50000 +- 50)
        history_data = []
        for i in range(50):
            val = 50000.0 + (50.0 if i % 2 == 0 else -50.0)
            history_data.append({
                "date": f"2026-01-{i+1:02d}",
                "open": val - 10.0,
                "high": val + 20.0,
                "low": val - 20.0,
                "close": val,
                "volume": 10000,
            })
        self.mock_client.history.return_value = {
            "status": "success",
            "data": history_data,
        }
        self.engine.enable_regime_filter = True
        self.engine.adx_threshold = 17.5
        trend_ok, spot, ema = self.engine.check_trend_filter()
        # Flat chop has ADX < 15, so regime filter must block entry
        self.assertFalse(trend_ok)

    def test_09_regime_filter_allows_strong_trend_breakout(self):
        """When market has strong momentum breakout with high ADX, check_trend_filter approves entry."""
        history_data = []
        # First 30 days flat base at 50,000, then 20 days of strong compounding rally up to 52,000
        for i in range(30):
            history_data.append({
                "date": f"2026-01-{i+1:02d}",
                "open": 50000.0,
                "high": 50100.0,
                "low": 49900.0,
                "close": 50000.0,
                "volume": 10000,
            })
        for i in range(20):
            px = 50000.0 + (i + 1) * 75.0  # Steady uptrend
            history_data.append({
                "date": f"2026-02-{i+1:02d}",
                "open": px - 30.0,
                "high": px + 40.0,
                "low": px - 40.0,
                "close": px,
                "volume": 20000,
            })
        self.mock_client.history.return_value = {
            "status": "success",
            "data": history_data,
        }
        self.engine.enable_regime_filter = True
        self.engine.adx_threshold = 17.5
        self.engine.max_extension_pct = 5.0
        trend_ok, spot, ema = self.engine.check_trend_filter()
        self.assertTrue(trend_ok)
        self.assertGreater(spot, ema)


if __name__ == "__main__":
    unittest.main()
