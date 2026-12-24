#!/usr/bin/env python3
"""
================================================================================
Test Suite: Futures-Level Risk Controls for BANKNIFTY Covered Call
Location: backtesting/banknifty_covered_call/test_futures_risk_control.py
================================================================================
Tests the proposed dual-leg risk architecture:
  1. Normal Bullish Target Hit (Call Decay)
  2. Call Premium Stop-Loss (Rapid rally beyond 3.0x premium)
  3. Futures-Level Catastrophe Stop-Loss (-2.5% breach on spot)
  4. Max Strategy Drawdown Cap (-₹30,000 net loss cap)
  5. Roll Threshold at DTE <= 10
  6. Prevention of "Profit Target" false label on market crashes
================================================================================
"""

import unittest
from dataclasses import dataclass
from typing import Optional, Dict, Any


@dataclass
class Position:
    fut_symbol: str
    fut_entry_price: float
    fut_qty: int
    call_symbol: str
    call_entry_price: float
    call_qty: int
    target_price: float
    stoploss_price: float
    roll_dte: int


class MockBankNiftyRiskManager:
    def __init__(
        self,
        fut_stoploss_pct: float = 0.025,
        max_drawdown_inr: float = 30000.0,
        target_pct: float = 0.90,
        stoploss_mult: float = 3.0,
        roll_dte: int = 10,
    ):
        self.fut_stoploss_pct = fut_stoploss_pct
        self.max_drawdown_inr = max_drawdown_inr
        self.target_pct = target_pct
        self.stoploss_mult = stoploss_mult
        self.roll_dte = roll_dte
        self.last_exit_reason: Optional[str] = None
        self.is_closed = False

    def evaluate_risk(self, pos: Position, spot: float, curr_call_price: float, dte_left: int) -> bool:
        """
        Evaluates risk on both legs.
        Returns True if an exit is triggered, False otherwise.
        """
        fut_m2m = (spot - pos.fut_entry_price) * pos.fut_qty
        call_m2m = (pos.call_entry_price - curr_call_price) * pos.call_qty
        net_m2m = fut_m2m + call_m2m
        fut_return_pct = (spot - pos.fut_entry_price) / pos.fut_entry_price

        # Guard 1: Futures Catastrophe Stop-Loss (-2.5%)
        if fut_return_pct <= -self.fut_stoploss_pct:
            self.last_exit_reason = f"FUTURES_STOP_LOSS_HIT ({fut_return_pct*100:.2f}%)"
            self.is_closed = True
            return True

        # Guard 2: Absolute Strategy Net Drawdown Cap (-₹30,000)
        if net_m2m <= -self.max_drawdown_inr:
            self.last_exit_reason = f"MAX_NET_DRAWDOWN_BREACHED (₹{net_m2m:,.2f})"
            self.is_closed = True
            return True

        # Guard 3: Call Profit Target (90% decay)
        if curr_call_price <= pos.target_price:
            if net_m2m > 0:
                self.last_exit_reason = "PROFIT_TARGET_HIT (90% Decay)"
            else:
                self.last_exit_reason = "BEARISH_DECAY_CLOSE (Net Negative)"
            self.is_closed = True
            return True

        # Guard 4: Call Stop Loss (3.0x premium multiplier)
        if curr_call_price >= pos.stoploss_price:
            self.last_exit_reason = "CALL_STOP_LOSS_HIT (3.0x Premium)"
            self.is_closed = True
            return True

        # Guard 5: Roll Threshold (DTE <= 10)
        if dte_left <= self.roll_dte:
            self.last_exit_reason = f"ROLL_THRESHOLD_REACHED (DTE <= {self.roll_dte})"
            self.is_closed = True
            return True

        return False


class TestBankNiftyFuturesRiskControl(unittest.TestCase):
    def setUp(self):
        self.rm = MockBankNiftyRiskManager(
            fut_stoploss_pct=0.025,
            max_drawdown_inr=30000.0,
            target_pct=0.90,
            stoploss_mult=3.0,
            roll_dte=10,
        )
        self.pos = Position(
            fut_symbol="BANKNIFTY27NOV26FUT",
            fut_entry_price=50000.0,
            fut_qty=30,
            call_symbol="BANKNIFTY27NOV2652000CE",
            call_entry_price=400.0,
            call_qty=30,
            target_price=40.0,
            stoploss_price=1200.0,
            roll_dte=10,
        )

    def test_normal_bullish_profit_target_hit(self):
        """Spot goes up moderately to 50,500; Call decays to 30. Net M2M is positive."""
        triggered = self.rm.evaluate_risk(self.pos, spot=50500.0, curr_call_price=30.0, dte_left=15)
        self.assertTrue(triggered)
        self.assertEqual(self.rm.last_exit_reason, "PROFIT_TARGET_HIT (90% Decay)")

    def test_downside_false_profit_target_deflection(self):
        """Spot crashes -2.0% to 49,000. Call delta collapses and price is 30. Net M2M is -₹18,900."""
        # fut_pnl = -1000 * 30 = -30,000; call_pnl = +370 * 30 = +11,100; net = -18,900
        triggered = self.rm.evaluate_risk(self.pos, spot=49000.0, curr_call_price=30.0, dte_left=15)
        self.assertTrue(triggered)
        self.assertEqual(self.rm.last_exit_reason, "BEARISH_DECAY_CLOSE (Net Negative)")

    def test_futures_catastrophe_stop_loss(self):
        """Spot drops -2.6% to 48,700."""
        triggered = self.rm.evaluate_risk(self.pos, spot=48700.0, curr_call_price=150.0, dte_left=15)
        self.assertTrue(triggered)
        self.assertIn("FUTURES_STOP_LOSS_HIT", self.rm.last_exit_reason)

    def test_max_strategy_net_drawdown_cap(self):
        """Net M2M exceeds -₹30,000."""
        # Spot drops to 48,800 (-2.4% -> avoids fut stop), Call is 200. fut_pnl = -36,000, call_pnl = +6,000. Net = -30,000
        triggered = self.rm.evaluate_risk(self.pos, spot=48760.0, curr_call_price=400.0, dte_left=15)
        self.assertTrue(triggered)
        self.assertIn("MAX_NET_DRAWDOWN_BREACHED", self.rm.last_exit_reason)

    def test_call_stop_loss_hit(self):
        """Call surges beyond 3.0x premium to 1,250 on massive rally."""
        triggered = self.rm.evaluate_risk(self.pos, spot=52500.0, curr_call_price=1250.0, dte_left=15)
        self.assertTrue(triggered)
        self.assertEqual(self.rm.last_exit_reason, "CALL_STOP_LOSS_HIT (3.0x Premium)")

    def test_roll_threshold_reached(self):
        """Position holds until DTE reaches 9."""
        triggered = self.rm.evaluate_risk(self.pos, spot=50200.0, curr_call_price=150.0, dte_left=9)
        self.assertTrue(triggered)
        self.assertIn("ROLL_THRESHOLD_REACHED", self.rm.last_exit_reason)


if __name__ == "__main__":
    unittest.main()
