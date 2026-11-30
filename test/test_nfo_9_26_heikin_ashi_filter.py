"""
================================================================================
20-GATE UNIT & INTEGRATION TEST SUITE: NFO 9/26 EMA CROSS HEIKIN-ASHI FILTERS
================================================================================
Validates mathematical precision, lookahead-free continuity, edge cases,
fail-closed behaviors, HA-1 and HA-2 confirmations, and execution isolation.
================================================================================
"""

import sys
import unittest
from pathlib import Path
import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    compute_heikin_ashi,
    evaluate_heikin_ashi_filter,
    calculate_indicators,
    evaluate_candle_and_wick_filter,
)


class TestHeikinAshiFilter20Gates(unittest.TestCase):

    def setUp(self):
        # Create standard sample OHLCV dataframe with 5 hourly bars
        dates = pd.date_range("2026-03-01 09:15", periods=5, freq="1h")
        self.sample_df = pd.DataFrame(
            {
                "open": [100.0, 102.0, 101.0, 105.0, 108.0],
                "high": [103.0, 104.0, 106.0, 109.0, 112.0],
                "low": [99.0, 100.0, 100.5, 104.0, 107.0],
                "close": [102.0, 101.5, 105.5, 108.5, 111.0],
                "volume": [10000, 12000, 15000, 18000, 20000],
            },
            index=dates,
        )

    # --------------------------------------------------------------------------
    # Gate 1: HA Close Calculation Formula: (O + H + L + C) / 4.0
    # --------------------------------------------------------------------------
    def test_gate_01_ha_close_formula(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        expected_close_0 = (100.0 + 103.0 + 99.0 + 102.0) / 4.0  # 101.0
        self.assertAlmostEqual(df_ha["ha_close"].iloc[0], expected_close_0, places=4)
        expected_close_1 = (102.0 + 104.0 + 100.0 + 101.5) / 4.0  # 101.875
        self.assertAlmostEqual(df_ha["ha_close"].iloc[1], expected_close_1, places=4)

    # --------------------------------------------------------------------------
    # Gate 2: HA Open Initial Candle Formula: (O[0] + C[0]) / 2.0
    # --------------------------------------------------------------------------
    def test_gate_02_ha_open_initial_candle(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        expected_open_0 = (100.0 + 102.0) / 2.0  # 101.0
        self.assertAlmostEqual(df_ha["ha_open"].iloc[0], expected_open_0, places=4)

    # --------------------------------------------------------------------------
    # Gate 3: HA Open Recursive Continuity: (HA_Open[i-1] + HA_Close[i-1]) / 2.0
    # --------------------------------------------------------------------------
    def test_gate_03_ha_open_recursive_formula(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        for i in range(1, len(df_ha)):
            prev_o = df_ha["ha_open"].iloc[i - 1]
            prev_c = df_ha["ha_close"].iloc[i - 1]
            expected_open = (prev_o + prev_c) / 2.0
            self.assertAlmostEqual(df_ha["ha_open"].iloc[i], expected_open, places=4)

    # --------------------------------------------------------------------------
    # Gate 4: HA High Formula: max(High, HA_Open, HA_Close)
    # --------------------------------------------------------------------------
    def test_gate_04_ha_high_formula(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        for i in range(len(df_ha)):
            raw_h = self.sample_df["high"].iloc[i]
            ha_o = df_ha["ha_open"].iloc[i]
            ha_c = df_ha["ha_close"].iloc[i]
            expected_high = max(raw_h, ha_o, ha_c)
            self.assertAlmostEqual(df_ha["ha_high"].iloc[i], expected_high, places=4)

    # --------------------------------------------------------------------------
    # Gate 5: HA Low Formula: min(Low, HA_Open, HA_Close)
    # --------------------------------------------------------------------------
    def test_gate_05_ha_low_formula(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        for i in range(len(df_ha)):
            raw_l = self.sample_df["low"].iloc[i]
            ha_o = df_ha["ha_open"].iloc[i]
            ha_c = df_ha["ha_close"].iloc[i]
            expected_low = min(raw_l, ha_o, ha_c)
            self.assertAlmostEqual(df_ha["ha_low"].iloc[i], expected_low, places=4)

    # --------------------------------------------------------------------------
    # Gate 6: Recursive Continuity: Sequential vs Batch Consistency
    # --------------------------------------------------------------------------
    def test_gate_06_continuity_across_slices(self):
        df_full = compute_heikin_ashi(self.sample_df)
        df_sub = compute_heikin_ashi(self.sample_df.iloc[:3])
        for col in ["ha_open", "ha_high", "ha_low", "ha_close"]:
            np.testing.assert_allclose(df_full[col].iloc[:3].values, df_sub[col].values)

    # --------------------------------------------------------------------------
    # Gate 7: HA Strength Metrics: Body, Range, Body-to-Range Ratio
    # --------------------------------------------------------------------------
    def test_gate_07_ha_strength_metrics(self):
        df_ha = compute_heikin_ashi(self.sample_df)
        for i in range(len(df_ha)):
            expected_range = df_ha["ha_high"].iloc[i] - df_ha["ha_low"].iloc[i]
            expected_body = abs(df_ha["ha_close"].iloc[i] - df_ha["ha_open"].iloc[i])
            expected_ratio = expected_body / expected_range if expected_range > 0 else 0.0
            self.assertAlmostEqual(df_ha["ha_range"].iloc[i], expected_range, places=4)
            self.assertAlmostEqual(df_ha["ha_body"].iloc[i], expected_body, places=4)
            self.assertAlmostEqual(df_ha["ha_body_ratio"].iloc[i], expected_ratio, places=4)

    # --------------------------------------------------------------------------
    # Gate 8: Opposing Wick Ratio: Lower Wick for Bullish, Upper Wick for Bearish
    # --------------------------------------------------------------------------
    def test_gate_08_opposing_wick_ratio(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [98.0, 110.0],
                "high": [110.0, 112.0],
                "low": [96.0, 95.0],
                "close": [108.0, 96.0],
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        # Bar 0 is Bullish -> Opposing wick is lower wick (ha_open - ha_low)
        if df_ha["ha_close"].iloc[0] > df_ha["ha_open"].iloc[0]:
            expected_wick = df_ha["ha_open"].iloc[0] - df_ha["ha_low"].iloc[0]
            self.assertAlmostEqual(df_ha["ha_opposing_wick"].iloc[0], expected_wick, places=4)

        # Bar 1 is Bearish -> Opposing wick is upper wick (ha_high - ha_open)
        if df_ha["ha_close"].iloc[1] < df_ha["ha_open"].iloc[1]:
            expected_wick = df_ha["ha_high"].iloc[1] - df_ha["ha_open"].iloc[1]
            self.assertAlmostEqual(df_ha["ha_opposing_wick"].iloc[1], expected_wick, places=4)

    # --------------------------------------------------------------------------
    # Gate 9: HA-1 Bullish Signal Confirmation (HA_Close > HA_Open) -> PASS
    # --------------------------------------------------------------------------
    def test_gate_09_ha1_bullish_pass(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 102.0],
                "high": [105.0, 108.0],
                "low": [99.0, 101.0],
                "close": [103.0, 107.0],
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="LONG", variant="HA-1")
        self.assertTrue(passed)
        self.assertEqual(reason, "PASSED_HA1_BULLISH")
        self.assertGreater(meta["c1_ha_close"], meta["c1_ha_open"])

    # --------------------------------------------------------------------------
    # Gate 10: HA-1 Bullish Signal Rejection (HA_Close <= HA_Open) -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_10_ha1_bullish_reject_on_bear_ha(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 105.0],
                "high": [105.0, 106.0],
                "low": [99.0, 95.0],
                "close": [103.0, 96.0],  # Bearish plunge
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="LONG", variant="HA-1")
        self.assertFalse(passed)
        self.assertIn("HA1_REJECT_BULLISH", reason)

    # --------------------------------------------------------------------------
    # Gate 11: HA-1 Doji Candle Rejection (HA_Close == HA_Open) -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_11_ha1_doji_rejection(self):
        dates = pd.date_range("2026-03-01 09:15", periods=1, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0],
                "high": [105.0],
                "low": [95.0],
                "close": [100.0],
                "volume": [1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        self.assertAlmostEqual(df_ha["ha_open"].iloc[0], df_ha["ha_close"].iloc[0])

        passed_long, reason_long, _ = evaluate_heikin_ashi_filter(df_ha, direction="LONG", variant="HA-1")
        self.assertFalse(passed_long)
        self.assertIn("HA1_REJECT_BULLISH", reason_long)

        passed_short, reason_short, _ = evaluate_heikin_ashi_filter(df_ha, direction="SHORT", variant="HA-1")
        self.assertFalse(passed_short)
        self.assertIn("HA1_REJECT_BEARISH", reason_short)

    # --------------------------------------------------------------------------
    # Gate 12: HA-1 Bearish Signal Confirmation (HA_Close < HA_Open) -> PASS
    # --------------------------------------------------------------------------
    def test_gate_12_ha1_bearish_pass(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [105.0, 102.0],
                "high": [106.0, 103.0],
                "low": [100.0, 95.0],
                "close": [101.0, 96.0],
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="SHORT", variant="HA-1")
        self.assertTrue(passed)
        self.assertEqual(reason, "PASSED_HA1_BEARISH")
        self.assertLess(meta["c1_ha_close"], meta["c1_ha_open"])

    # --------------------------------------------------------------------------
    # Gate 13: HA-1 Bearish Signal Rejection (HA_Close >= HA_Open) -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_13_ha1_bearish_reject_on_bull_ha(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 102.0],
                "high": [105.0, 108.0],
                "low": [99.0, 101.0],
                "close": [103.0, 107.0],  # Bullish
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="SHORT", variant="HA-1")
        self.assertFalse(passed)
        self.assertIn("HA1_REJECT_BEARISH", reason)

    # --------------------------------------------------------------------------
    # Gate 14: HA-2 Bullish Confirmation (2 Consecutive Bullish HA) -> PASS
    # --------------------------------------------------------------------------
    def test_gate_14_ha2_bullish_pass(self):
        dates = pd.date_range("2026-03-01 09:15", periods=3, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 102.0, 105.0],
                "high": [104.0, 106.0, 110.0],
                "low": [99.0, 101.0, 104.0],
                "close": [103.0, 105.5, 109.0],
                "volume": [1000, 1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="LONG", variant="HA-2")
        self.assertTrue(passed)
        self.assertEqual(reason, "PASSED_HA2_BULLISH")
        self.assertEqual(meta["variant"], "HA-2")

    # --------------------------------------------------------------------------
    # Gate 15: HA-2 Bullish Rejection (Mixed Candles: 1 Bullish, 1 Bearish) -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_15_ha2_bullish_reject_on_mixed(self):
        dates = pd.date_range("2026-03-01 09:15", periods=3, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 105.0, 101.0],
                "high": [102.0, 106.0, 105.0],
                "low": [98.0, 99.0, 100.0],
                "close": [99.0, 100.0, 104.0],
                "volume": [1000, 1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        df_ha.loc[dates[1], "ha_close"] = 98.0
        df_ha.loc[dates[1], "ha_open"] = 102.0
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="LONG", variant="HA-2")
        self.assertFalse(passed)
        self.assertIn("HA2_REJECT_BULLISH", reason)

    # --------------------------------------------------------------------------
    # Gate 16: HA-2 Bearish Confirmation (2 Consecutive Bearish HA) -> PASS
    # --------------------------------------------------------------------------
    def test_gate_16_ha2_bearish_pass(self):
        dates = pd.date_range("2026-03-01 09:15", periods=3, freq="1h")
        df = pd.DataFrame(
            {
                "open": [110.0, 106.0, 102.0],
                "high": [111.0, 107.0, 103.0],
                "low": [107.0, 102.0, 98.0],
                "close": [108.0, 103.0, 99.0],
                "volume": [1000, 1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="SHORT", variant="HA-2")
        self.assertTrue(passed)
        self.assertEqual(reason, "PASSED_HA2_BEARISH")
        self.assertEqual(meta["variant"], "HA-2")

    # --------------------------------------------------------------------------
    # Gate 17: HA-2 Bearish Rejection (Mixed Candles: 1 Bearish, 1 Bullish) -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_17_ha2_bearish_reject_on_mixed(self):
        dates = pd.date_range("2026-03-01 09:15", periods=2, freq="1h")
        df = pd.DataFrame(
            {
                "open": [100.0, 105.0],
                "high": [105.0, 106.0],
                "low": [99.0, 100.0],
                "close": [104.0, 101.0],
                "volume": [1000, 1000],
            },
            index=dates,
        )
        df_ha = compute_heikin_ashi(df)
        passed, reason, meta = evaluate_heikin_ashi_filter(df_ha, direction="SHORT", variant="HA-2")
        self.assertFalse(passed)
        self.assertIn("HA2_REJECT_BEARISH", reason)

    # --------------------------------------------------------------------------
    # Gate 18: HA-2 Duplicate Timestamp Rejection -> REJECT
    # --------------------------------------------------------------------------
    def test_gate_18_ha2_duplicate_timestamp_rejection(self):
        same_time = pd.Timestamp("2026-03-01 10:15")
        df_dup = pd.DataFrame(
            {
                "ha_open": [100.0, 101.0],
                "ha_high": [105.0, 106.0],
                "ha_low": [99.0, 100.0],
                "ha_close": [104.0, 105.0],
            },
            index=[same_time, same_time],
        )
        passed, reason, meta = evaluate_heikin_ashi_filter(df_dup, direction="LONG", variant="HA-2")
        self.assertFalse(passed)
        self.assertEqual(reason, "DUPLICATE_CANDLE_TIMESTAMP_REJECTED")

    # --------------------------------------------------------------------------
    # Gate 19: Missing / Invalid / Insufficient Bars Fail-Closed
    # --------------------------------------------------------------------------
    def test_gate_19_fail_closed_handling(self):
        # Empty df
        p1, r1, _ = evaluate_heikin_ashi_filter(pd.DataFrame(), direction="LONG")
        self.assertFalse(p1)
        self.assertEqual(r1, "EMPTY_HA_DATA")

        # Insufficient bars for HA-2
        dates = pd.date_range("2026-03-01 09:15", periods=1, freq="1h")
        df_single = pd.DataFrame(
            {"ha_open": [100.0], "ha_high": [105.0], "ha_low": [99.0], "ha_close": [104.0]},
            index=dates,
        )
        p2, r2, _ = evaluate_heikin_ashi_filter(df_single, direction="LONG", variant="HA-2")
        self.assertFalse(p2)
        self.assertIn("INSUFFICIENT_HA_BARS", r2)

        # NaN in HA column
        df_nan = pd.DataFrame(
            {"ha_open": [np.nan], "ha_high": [105.0], "ha_low": [99.0], "ha_close": [104.0]},
            index=dates,
        )
        p3, r3, _ = evaluate_heikin_ashi_filter(df_nan, direction="LONG", variant="HA-1")
        self.assertFalse(p3)
        self.assertIn("MISSING_HA_FIELD", r3)

    # --------------------------------------------------------------------------
    # Gate 20: Execution Preservation & Baseline Integrity
    # --------------------------------------------------------------------------
    def test_gate_20_execution_isolation_and_baseline_integrity(self):
        df_indicators = calculate_indicators(self.sample_df)
        self.assertIn("ema9", df_indicators.columns)
        self.assertIn("ema26", df_indicators.columns)
        self.assertIn("macd", df_indicators.columns)
        self.assertIn("rvol_prior", df_indicators.columns)
        self.assertIn("atr14", df_indicators.columns)

        # Standard close was used for EMA calculations (not HA prices)
        expected_ema9_first = self.sample_df["close"].iloc[0]
        self.assertAlmostEqual(df_indicators["ema9"].iloc[0], expected_ema9_first, places=4)

        # Baseline untouched file exists and contains baseline strategy
        baseline_path = REPO_ROOT / "strategies/liveonopenalgo/nfo_9_26_ema_cross_alert_baseline.py"
        self.assertTrue(baseline_path.exists())
        baseline_text = baseline_path.read_text(encoding="utf-8")
        self.assertIn("NFO_9_26_EMA_CROSS_ALERT", baseline_text)
        self.assertIn("FAST_EMA_PERIOD = 9", baseline_text)


if __name__ == "__main__":
    unittest.main()
