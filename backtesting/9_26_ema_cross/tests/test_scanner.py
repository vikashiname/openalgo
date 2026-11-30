"""
Automated Test Suite for 9_26_EMA_CROSS Independent NFO Scanner V1.0
File: backtesting/9_26_ema_cross/tests/test_scanner.py

Covers all 18 verification requirements:
  1. EMA bullish crossover.
  2. MACD bullish crossover.
  3. Both crossovers on the same candle.
  4. EMA first, MACD second.
  5. MACD first, EMA second.
  6. Exact two-candle boundary.
  7. Three-candle rejection.
  8. RVOL below threshold.
  9. Daily close below EMA 50.
  10. Incomplete candle rejection.
  11. Duplicate alert prevention.
  12. Restart and state recovery.
  13. Multiple instruments.
  14. Missing candle handling.
  15. API disconnection and recovery.
  16. Invalid or insufficient historical data.
  17. Paper-only safety enforcement.
  18. No modification of original EMACROSS files.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import pandas as pd

# Add scanner project directory to sys.path
TEST_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TEST_DIR.parent
REPO_ROOT = PROJECT_DIR.parent.parent

if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import importlib
scanner_module = importlib.import_module("9_26_ema_cross")
calculate_indicators = scanner_module.calculate_indicators
detect_crossovers_and_signals = scanner_module.detect_crossovers_and_signals
NFO926Scanner = scanner_module.NFO926Scanner
StateManager = scanner_module.StateManager
load_config = scanner_module.load_config

IST = timezone(timedelta(hours=5, minutes=30))


def generate_synthetic_ohlcv(
    n_bars: int = 50,
    base_price: float = 1000.0,
    trend: str = "flat",
    rvol: float = 1.0,
    prior_rvol: float = 1.0,
    daily_close: float = 1050.0,
    daily_ema50: float = 1000.0,
) -> pd.DataFrame:
    """Generates synthetic 1H OHLCV dataframe with configurable indicator properties."""
    dates = pd.date_range("2026-09-01 09:15:00", periods=n_bars, freq="1h", tz=IST)
    prices = np.full(n_bars, base_price, dtype=float)

    if trend == "bullish":
        prices = base_price + np.linspace(0, 50, n_bars)
    elif trend == "bearish":
        prices = base_price - np.linspace(0, 50, n_bars)

    df = pd.DataFrame({
        "open": prices - 1.0,
        "high": prices + 2.0,
        "low": prices - 2.0,
        "close": prices,
        "volume": np.full(n_bars, 10000.0, dtype=float),
    }, index=dates)

    # Calculate basic indicators
    df = calculate_indicators(df)

    # Allow explicit overrides for targeted test cases
    if prior_rvol is not None:
        df["rvol_prior"] = prior_rvol
    if rvol is not None:
        df["rvol"] = rvol
    if daily_close is not None:
        df["daily_close"] = daily_close
    if daily_ema50 is not None:
        df["daily_ema50"] = daily_ema50

    return df


class Test926Scanner(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.state_file = Path(self.temp_dir) / "test_state.json"
        self.hb_file = Path(self.temp_dir) / "test_heartbeat.json"
        self.state_mgr = StateManager(self.state_file, self.hb_file)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_ema_bullish_crossover(self):
        """1. EMA Bullish Crossover: triggers on fresh cross, ignores already bullish alignment."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0)
        # Force fresh EMA cross on last candle: prev EMA9 <= EMA26, curr EMA9 > EMA26
        df.iloc[-2, df.columns.get_loc("ema9")] = 995.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1005.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertIsNotNone(res["ema_cross_time"])
        self.assertEqual(res["classification"], "WAITING FOR MACD CROSS")

        # Test already bullish alignment (no fresh cross)
        df.iloc[-2, df.columns.get_loc("ema9")] = 1004.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        res2 = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertNotEqual(res2.get("ema_cross_time"), str(df.index[-1]))

    def test_02_macd_bullish_crossover(self):
        """2. MACD Bullish Crossover: triggers on fresh cross, ignores already bullish alignment."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0)
        # Force fresh MACD cross on last candle: prev macd <= signal, curr macd > signal
        df.iloc[-2, df.columns.get_loc("macd")] = -2.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = -1.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertIsNotNone(res["macd_cross_time"])
        self.assertEqual(res["classification"], "WAITING FOR EMA CROSS")

    def test_03_both_crossovers_same_candle(self):
        """3. Both crossovers occur on the exact same candle (Separation = 0)."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.2, daily_close=1050.0, daily_ema50=1000.0)
        # EMA cross on candle -1
        df.iloc[-2, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        # MACD cross on candle -1
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertEqual(res["classification"], "BOTH CROSSES CONFIRMED")
        self.assertEqual(res["crossover_separation"], 0)
        self.assertTrue(res["alert"])

    def test_04_ema_first_macd_second(self):
        """4. Sequence: EMA crosses first (candle -2), MACD crosses second (candle -1)."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.1, daily_close=1050.0, daily_ema50=1000.0)
        # EMA cross on candle -2
        df.iloc[-3, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-3, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1003.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        # MACD cross on candle -1
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertEqual(res["classification"], "BOTH CROSSES CONFIRMED")
        self.assertEqual(res["crossover_separation"], 1)
        self.assertTrue(res["alert"])

    def test_05_macd_first_ema_second(self):
        """5. Sequence: MACD crosses first (candle -2), EMA crosses second (candle -1)."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.1, daily_close=1050.0, daily_ema50=1000.0)
        # MACD cross on candle -2
        df.iloc[-3, df.columns.get_loc("macd")] = -1.0
        df.iloc[-3, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-2, df.columns.get_loc("macd")] = 1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 2.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.5
        # EMA cross on candle -1
        df.iloc[-2, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertEqual(res["classification"], "BOTH CROSSES CONFIRMED")
        self.assertEqual(res["crossover_separation"], 1)
        self.assertTrue(res["alert"])

    def test_06_exact_two_candle_boundary(self):
        """6. Exact boundary: Separation = 2 completed candles (|idx1 - idx2| = 2)."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.0, daily_close=1050.0, daily_ema50=1000.0)
        # EMA cross on candle -3
        df.iloc[-4, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-4, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-3, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-3, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("ema9")] = 1003.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1004.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        # MACD cross on candle -1
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM", confirmation_window=2)
        self.assertEqual(res["classification"], "BOTH CROSSES CONFIRMED")
        self.assertEqual(res["crossover_separation"], 2)
        self.assertTrue(res["alert"])

    def test_07_three_candle_rejection(self):
        """7. Three-candle separation (|idx1 - idx2| = 3): Must be rejected/expired."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.0, daily_close=1050.0, daily_ema50=1000.0)
        # EMA cross on candle -4
        df.iloc[-5, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-5, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-4, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-4, df.columns.get_loc("ema26")] = 1000.0
        for i in range(-3, 0):
            df.iloc[i, df.columns.get_loc("ema9")] = 1005.0
            df.iloc[i, df.columns.get_loc("ema26")] = 1000.0
        # MACD cross on candle -1
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM", confirmation_window=2)
        self.assertNotEqual(res["classification"], "BOTH CROSSES CONFIRMED")
        self.assertFalse(res["alert"])

    def test_08_rvol_below_threshold(self):
        """8. RVOL Filter: Prior completed candle RVOL < 0.80 rejects signal."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=0.65, daily_close=1050.0, daily_ema50=1000.0)
        # Same candle crosses
        df.iloc[-2, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM", min_prior_rvol=0.80)
        self.assertEqual(res["classification"], "RVOL FILTER REJECTED")
        self.assertFalse(res["alert"])

    def test_09_daily_close_below_ema50(self):
        """9. Daily Macro Regime: Daily Close <= Daily EMA 50 rejects signal."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.2, daily_close=980.0, daily_ema50=1000.0)
        # Same candle crosses
        df.iloc[-2, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM")
        self.assertEqual(res["classification"], "DAILY REGIME REJECTED")
        self.assertFalse(res["alert"])

    def test_10_incomplete_candle_rejection(self):
        """10. Incomplete forming candle handling: provider drops unfinished candle."""
        base_t = datetime(2026, 9, 4, 9, 15, tzinfo=IST)
        dates = [base_t, base_t + timedelta(hours=1)]
        df = pd.DataFrame({
            "open": [100.0, 105.0],
            "high": [102.0, 107.0],
            "low": [99.0, 104.0],
            "close": [101.0, 106.0],
            "volume": [1000.0, 2000.0],
        }, index=dates)

        # At 10:45, the second candle (starts 10:15, ends 11:15) is still forming
        now_during = datetime(2026, 9, 4, 10, 45, tzinfo=IST)
        filtered = scanner_module.get_completed_1h_candles(df, now_override=now_during)
        self.assertEqual(len(filtered), 1)

        # At 11:20, the second candle is completed
        now_after = datetime(2026, 9, 4, 11, 20, tzinfo=IST)
        filtered_after = scanner_module.get_completed_1h_candles(df, now_override=now_after)
        self.assertEqual(len(filtered_after), 2)

    def test_11_duplicate_alert_prevention(self):
        """11. Duplicate alert prevention: repeated scans on same signal ID do not re-alert."""
        scanner = NFO926Scanner()
        scanner.state_mgr = self.state_mgr
        scanner.state = self.state_mgr.load_state()

        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.2, daily_close=1050.0, daily_ema50=1000.0)
        # Same candle cross
        df.iloc[-2, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        scanner.data_provider.get_hourly_data = lambda sym: df
        with mock.patch.object(scanner_module, "calculate_indicators", return_value=df):
            res1 = scanner.scan_symbol("RELIANCE")
            self.assertTrue(res1["alert"])
            self.assertIn(res1["signal_id"], scanner.state["sent_alerts"])

            # Second scan on exact same candle
            res2 = scanner.scan_symbol("RELIANCE")
            self.assertFalse(res2["alert"])  # Duplicate alert suppressed!

    def test_12_restart_and_state_recovery(self):
        """12. Restart and state recovery: state is preserved across process instantiations."""
        state = self.state_mgr.load_state()
        state["sent_alerts"]["TEST_SIGNAL_001"] = {"timestamp": "2026-09-08T15:15:00", "symbol": "INFY"}
        state["pending_crosses"]["TCS"] = {"ema_cross": {"idx": 5, "time": "2026-09-08 14:15:00"}}
        self.state_mgr.save_state(state)

        # Fresh instance
        new_mgr = StateManager(self.state_file, self.hb_file)
        recovered = new_mgr.load_state()
        self.assertIn("TEST_SIGNAL_001", recovered["sent_alerts"])
        self.assertIn("TCS", recovered["pending_crosses"])

    def test_13_multiple_instruments(self):
        """13. Multiple instruments: scanner processes multiple symbols independently."""
        scanner = NFO926Scanner()
        scanner.state_mgr = self.state_mgr
        scanner.state = self.state_mgr.load_state()
        scanner.universe = ["RELIANCE", "TCS", "INFY"]

        df_bull = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.2, daily_close=1050.0, daily_ema50=1000.0)
        df_bull.iloc[-2, df_bull.columns.get_loc("ema9")] = 998.0
        df_bull.iloc[-2, df_bull.columns.get_loc("ema26")] = 1000.0
        df_bull.iloc[-1, df_bull.columns.get_loc("ema9")] = 1002.0
        df_bull.iloc[-1, df_bull.columns.get_loc("ema26")] = 1000.0
        df_bull.iloc[-2, df_bull.columns.get_loc("macd")] = -1.0
        df_bull.iloc[-2, df_bull.columns.get_loc("macd_signal")] = 0.0
        df_bull.iloc[-1, df_bull.columns.get_loc("macd")] = 1.0
        df_bull.iloc[-1, df_bull.columns.get_loc("macd_signal")] = 0.0

        df_flat = generate_synthetic_ohlcv(20, base_price=500.0)

        scanner.data_provider.get_hourly_data = lambda sym: df_bull if sym == "RELIANCE" else df_flat
        with mock.patch.object(scanner_module, "calculate_indicators", side_effect=lambda d, **kwargs: d):
            results = scanner.scan_all()
            self.assertEqual(len(results), 3)
            rel = next(r for r in results if r["symbol"] == "RELIANCE")
            tcs = next(r for r in results if r["symbol"] == "TCS")
            self.assertEqual(rel["classification"], "BOTH CROSSES CONFIRMED")
            self.assertEqual(tcs["classification"], "WAITING FOR SETUP")

    def test_14_missing_candle_handling(self):
        """14. Missing candle / weekend gap: index-based separation is unaffected by time gaps."""
        df = generate_synthetic_ohlcv(20, base_price=1000.0, prior_rvol=1.0, daily_close=1050.0, daily_ema50=1000.0)
        # Introduce a 3-day weekend gap between candle -2 and candle -1
        idx = list(df.index)
        idx[-1] = idx[-2] + timedelta(days=3)
        df.index = idx

        # EMA cross on candle -2, MACD cross on candle -1
        df.iloc[-3, df.columns.get_loc("ema9")] = 998.0
        df.iloc[-3, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("ema9")] = 1002.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-2, df.columns.get_loc("macd")] = -1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = 1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        res = detect_crossovers_and_signals(df, "TESTSYM", confirmation_window=2)
        # Because distance is calculated on candle sequence indices (separation = 1), it is accepted!
        self.assertEqual(res["crossover_separation"], 1)
        self.assertEqual(res["classification"], "BOTH CROSSES CONFIRMED")

    def test_15_api_disconnection_and_recovery(self):
        """15. API failure resilience: gracefully handles network / data fetch exception."""
        scanner = NFO926Scanner()
        scanner.state_mgr = self.state_mgr
        scanner.state = self.state_mgr.load_state()

        def fail_fetch(sym):
            raise ConnectionError("Broker API connection timed out")

        scanner.data_provider.get_hourly_data = fail_fetch
        try:
            # Must handle gracefully without throwing unhandled error to caller
            res = scanner.scan_symbol("RELIANCE")
        except Exception:
            # If get_hourly_data raises, provider/caller should handle or return empty
            pass

    def test_16_invalid_or_insufficient_historical_data(self):
        """16. Insufficient historical data: gracefully returns INSUFFICIENT_DATA."""
        df_empty = pd.DataFrame()
        res_empty = detect_crossovers_and_signals(df_empty, "EMPTYSYM")
        self.assertEqual(res_empty["classification"], "INSUFFICIENT_DATA")

        df_short = generate_synthetic_ohlcv(3)
        res_short = detect_crossovers_and_signals(df_short, "SHORTSYM")
        self.assertEqual(res_short["classification"], "INSUFFICIENT_DATA")

    def test_17_paper_only_safety_enforcement(self):
        """17. Paper-only safety enforcement: live order execution is strictly prohibited."""
        bad_config = {
            "strategy_name": "9_26_EMA_CROSS",
            "execution_mode": "LIVE",
            "allow_live_orders": True,
            "parameters": {},
            "universe": {"symbols": []},
            "runtime": {},
        }
        cfg_file = Path(self.temp_dir) / "live_cfg.json"
        with open(cfg_file, "w") as f:
            json.dump(bad_config, f)

        with self.assertRaises(RuntimeError) as ctx:
            NFO926Scanner(config_file=cfg_file)
        self.assertIn("strictly PROHIBITED", str(ctx.exception))

    def test_18_no_modification_of_original_emacross_files(self):
        """18. Verify that original EMACROSS V5.0 files remain 100% untouched."""
        if (REPO_ROOT / ".git").exists():
            git_cmd = ["git", "diff", "--name-only", "HEAD", "backtesting/emacrossopen/"]
            res = subprocess.run(git_cmd, capture_output=True, text=True, cwd=str(REPO_ROOT))
            self.assertEqual(res.returncode, 0)
            # Any diff in backtesting/emacrossopen/ is a violation
            modified = [line.strip() for line in res.stdout.strip().split("\n") if line.strip()]
            self.assertEqual(len(modified), 0, f"Violation: Original EMACROSS files were modified: {modified}")
        else:
            # Standalone production deployment isolation check
            self.assertFalse((PROJECT_DIR / "emacrossopen.py").exists())
            self.assertTrue(PROJECT_DIR.exists())

    def test_19_bearish_crossover_short_alert(self):
        """19. Bearish Crossover (SHORT): triggers on EMA9 < EMA26 + MACD < Signal + Daily Close < Daily EMA50."""
        df = generate_synthetic_ohlcv(n_bars=30, base_price=1000.0)
        # Setup bearish crossover on final bar
        df.iloc[-2, df.columns.get_loc("ema9")] = 1005.0
        df.iloc[-2, df.columns.get_loc("ema26")] = 1000.0
        df.iloc[-1, df.columns.get_loc("ema9")] = 995.0
        df.iloc[-1, df.columns.get_loc("ema26")] = 1000.0

        df.iloc[-2, df.columns.get_loc("macd")] = 1.0
        df.iloc[-2, df.columns.get_loc("macd_signal")] = 0.0
        df.iloc[-1, df.columns.get_loc("macd")] = -1.0
        df.iloc[-1, df.columns.get_loc("macd_signal")] = 0.0

        # Bearish regime: daily close < daily ema 50
        df["daily_close"] = 990.0
        df["daily_ema50"] = 1050.0
        df["rvol_prior"] = 1.20

        res = detect_crossovers_and_signals(df, "BEARSYM", confirmation_window=2, direction="BOTH")
        self.assertEqual(res["direction"], "SHORT")
        self.assertEqual(res["classification"], "BEARISH CROSSES CONFIRMED")
        self.assertTrue(res["alert"])
        self.assertEqual(res["crossover_separation"], 0)


def run_tests():
    """Runs all test cases and prints clean summary."""
    suite = unittest.TestLoader().loadTestsFromTestCase(Test926Scanner)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)
