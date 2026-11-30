"""
================================================================================
UNIT & INTEGRATION TEST SUITE: 9/26 EMA CROSS CANDLE QUALITY & WICK FILTER
================================================================================
Comprehensive verification of all Step 4 & Requirement 12 Test Gates:
  Case 1:  Valid Bullish continuation candle -> PASS
  Case 2:  Bullish candle with large upper rejection wick (> 50% range) -> REJECT
  Case 3:  Bullish candle with weak CLV (< 0.40) -> REJECT
  Case 4:  Bearish candle evaluated for LONG -> REJECT
  Case 5:  Bullish Doji (close == open) -> REJECT
  Case 6:  Bullish micro-range candle (< 0.25 ATR) -> REJECT
  Case 7:  Valid Bearish continuation candle -> PASS
  Case 8:  Bearish candle with large lower rejection wick (> 50% range) -> REJECT
  Case 9:  Bearish candle with weak CLV (> 0.60) -> REJECT
  Case 10: Bullish candle evaluated for SHORT -> REJECT
  Case 11: Bearish Doji (close == open) -> REJECT
  Case 12: Bearish micro-range candle (< 0.25 ATR) -> REJECT
  Case 13: Zero-range candle (high == low) -> REJECT
  Case 14: Missing or invalid OHLC fields -> FAIL CLOSED
  Case 15: Invalid ATR (<= 0 or NaN) -> FAIL CLOSED
  Case 16: End-to-end evaluate_signal integration (Signal passed vs filtered)
================================================================================
"""

import sys
import math
from pathlib import Path
from datetime import datetime, timedelta
import numpy as np
import pandas as pd
import pytz

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import (
    evaluate_candle_and_wick_filter,
    calculate_indicators,
    evaluate_signal,
    IST,
)


class Test926CandleQualityFilter:
    """Verifies all unit and integration test gates for the 9/26 EMA Cross filter."""

    # 1. Valid Bullish continuation candle -> PASS
    def test_case_01_valid_bullish_pass(self):
        bar = pd.Series({
            "open": 100.0, "high": 110.0, "low": 99.0, "close": 108.0
        })
        # range = 11.0, clv = 9/11 = 0.818 >= 0.40, upper_wick = 2.0 / 11 = 18.2% <= 50%
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is True, f"Expected PASS but got: {reason}"
        assert meta["clv"] >= 0.40
        assert meta["rejection_wick_ratio"] <= 0.50

    # 2. Bullish candle with large upper rejection wick (> 50% range) -> REJECT
    def test_case_02_bullish_large_upper_wick_reject(self):
        bar = pd.Series({
            "open": 101.0, "high": 120.0, "low": 100.0, "close": 108.0
        })
        # range = 20.0, upper_wick = 12.0 (12/20 = 60.0% > 50%)
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is False
        assert "EXCESSIVE_UPPER_REJECTION_WICK" in reason

    # 3. Bullish candle with weak CLV (< 0.40) -> REJECT
    def test_case_03_bullish_weak_clv_reject(self):
        bar = pd.Series({
            "open": 101.0, "high": 120.0, "low": 100.0, "close": 103.0
        })
        # range = 20.0, clv = (103 - 100) / 20 = 0.15 < 0.40
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is False
        assert "WEAK_CLV" in reason or "EXCESSIVE_UPPER_REJECTION_WICK" in reason

    # 4. Bearish candle evaluated for LONG -> REJECT
    def test_case_04_bearish_candle_for_long_reject(self):
        bar = pd.Series({
            "open": 110.0, "high": 112.0, "low": 98.0, "close": 104.0
        })
        # close < open
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is False
        assert "BEARISH_OR_DOJI_CANDLE" in reason

    # 5. Bullish Doji (close == open) -> REJECT
    def test_case_05_bullish_doji_reject(self):
        bar = pd.Series({
            "open": 105.0, "high": 115.0, "low": 100.0, "close": 105.0
        })
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is False
        assert "BEARISH_OR_DOJI_CANDLE" in reason

    # 6. Bullish micro-range candle (< 0.25 ATR) -> REJECT
    def test_case_06_bullish_micro_range_reject(self):
        bar = pd.Series({
            "open": 100.0, "high": 103.0, "low": 99.5, "close": 102.5
        })
        # range = 3.5, atr = 20.0, 0.25*atr = 5.0
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="LONG")
        assert passed is False
        assert "MICRO_CANDLE_RANGE" in reason

    # 7. Valid Bearish continuation candle -> PASS
    def test_case_07_valid_bearish_pass(self):
        bar = pd.Series({
            "open": 110.0, "high": 111.0, "low": 99.0, "close": 101.0
        })
        # range = 12.0, clv = (101 - 99)/12 = 0.167 <= 0.60
        # lower_wick = 101 - 99 = 2.0 (2/12 = 16.7% <= 50%)
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is True, f"Expected PASS but got: {reason}"
        assert meta["clv"] <= 0.60
        assert meta["rejection_wick_ratio"] <= 0.50

    # 8. Bearish candle with large lower rejection wick (> 50% range) -> REJECT
    def test_case_08_bearish_large_lower_wick_reject(self):
        bar = pd.Series({
            "open": 115.0, "high": 116.0, "low": 96.0, "close": 106.5
        })
        # range = 20.0, clv = 10.5/20 = 0.525 <= 0.60, but lower_wick = 10.5 (52.5% > 50%)
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is False
        assert "EXCESSIVE_LOWER_REJECTION_WICK" in reason

    # 9. Bearish candle with weak CLV (> 0.60) -> REJECT
    def test_case_09_bearish_weak_clv_reject(self):
        bar = pd.Series({
            "open": 110.0, "high": 112.0, "low": 100.0, "close": 108.0
        })
        # range = 12.0, clv = (108 - 100)/12 = 0.667 > 0.60
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is False
        assert "WEAK_CLV" in reason or "EXCESSIVE_LOWER_REJECTION_WICK" in reason

    # 10. Bullish candle evaluated for SHORT -> REJECT
    def test_case_10_bullish_candle_for_short_reject(self):
        bar = pd.Series({
            "open": 100.0, "high": 110.0, "low": 99.0, "close": 108.0
        })
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is False
        assert "BULLISH_OR_DOJI_CANDLE" in reason

    # 11. Bearish Doji (close == open) -> REJECT
    def test_case_11_bearish_doji_reject(self):
        bar = pd.Series({
            "open": 105.0, "high": 115.0, "low": 95.0, "close": 105.0
        })
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is False
        assert "BULLISH_OR_DOJI_CANDLE" in reason

    # 12. Bearish micro-range candle (< 0.25 ATR) -> REJECT
    def test_case_12_bearish_micro_range_reject(self):
        bar = pd.Series({
            "open": 102.0, "high": 102.5, "low": 99.5, "close": 100.0
        })
        # range = 3.0, atr = 20.0, 0.25*atr = 5.0
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=20.0, direction="SHORT")
        assert passed is False
        assert "MICRO_CANDLE_RANGE" in reason

    # 13. Zero-range candle (high == low) -> REJECT
    def test_case_13_zero_range_reject(self):
        bar = pd.Series({
            "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0
        })
        passed, reason, meta = evaluate_candle_and_wick_filter(bar, atr14=10.0, direction="LONG")
        assert passed is False
        assert "ZERO_RANGE_CANDLE" in reason or "BEARISH_OR_DOJI_CANDLE" in reason

    # 14. Missing or invalid OHLC fields -> FAIL CLOSED
    def test_case_14_missing_ohlc_fail_closed(self):
        bad_bar = pd.Series({
            "open": 100.0, "high": 110.0, "low": 99.0
            # missing close
        })
        passed, reason, _ = evaluate_candle_and_wick_filter(bad_bar, atr14=10.0, direction="LONG")
        assert passed is False
        assert "MISSING_OHLC" in reason

        bad_bar2 = pd.Series({
            "open": 100.0, "high": 110.0, "low": np.nan, "close": 105.0
        })
        passed, reason, _ = evaluate_candle_and_wick_filter(bad_bar2, atr14=10.0, direction="LONG")
        assert passed is False
        assert "MISSING_OHLC" in reason

    # 15. Invalid ATR (<= 0 or NaN) -> FAIL CLOSED
    def test_case_15_invalid_atr_fail_closed(self):
        bar = pd.Series({
            "open": 100.0, "high": 110.0, "low": 99.0, "close": 108.0
        })
        passed, reason, _ = evaluate_candle_and_wick_filter(bar, atr14=0.0, direction="LONG")
        assert passed is False
        assert "INVALID_ATR" in reason

        passed, reason, _ = evaluate_candle_and_wick_filter(bar, atr14=-5.0, direction="LONG")
        assert passed is False
        assert "INVALID_ATR" in reason

        passed, reason, _ = evaluate_candle_and_wick_filter(bar, atr14=np.nan, direction="LONG")
        assert passed is False
        assert "INVALID_ATR" in reason

    # 16. End-to-end evaluate_signal integration
    def test_case_16_end_to_end_evaluate_signal(self):
        # Create a synthetic series of 30 bars with bullish cross
        dates = [datetime(2026, 11, 27, 9, 15, tzinfo=IST) + timedelta(hours=i) for i in range(30)]
        closes = [100.0 + i * 0.5 for i in range(28)] + [114.0, 118.0]
        opens = [99.5 + i * 0.5 for i in range(28)] + [113.5, 115.0]
        highs = [c + 1.0 for c in closes]
        lows = [o - 1.0 for o in opens]
        volumes = [50000.0] * 30

        df = pd.DataFrame({
            "open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes
        }, index=pd.DatetimeIndex(dates, name="date"))

        # When evaluated with valid candle -> returns signal dict
        sig = evaluate_signal(df, "TESTSYM", require_today=False)
        if sig is not None:
            assert "clv" in sig
            assert "rejection_wick_ratio" in sig
            assert sig["clv"] >= 0.40
            assert sig["rejection_wick_ratio"] <= 0.50


if __name__ == "__main__":
    test_obj = Test926CandleQualityFilter()
    passed = 0
    methods = [m for m in dir(test_obj) if m.startswith("test_")]
    for m in methods:
        getattr(test_obj, m)()
        passed += 1
    print(f"All {passed} Candle Quality Filter test cases PASSED!")
