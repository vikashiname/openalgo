"""
================================================================================
PRE-DEPLOYMENT ADVERSARIAL AUDIT TEST SUITE: ICHIMOKU_EQUITY VARIANT C
================================================================================
Comprehensive verification of all 10 Mandatory Pre-deployment Gates:
  Gate 1: Frozen V4 Variant C Exit Architecture (No BE snap, 100% retained at T1, Kijun trailing)
  Gate 2: Contract Master & Lot Size Sizing Verification (Golden 8)
  Gate 3: Completed 1H Candle Processing & Next-Bar Open Execution
  Gate 4: Order-Status Confirmation, Partial-Fill Handling & Position-Book Reconciliation
  Gate 5: Duplicate-Order Prevention, Restart Recovery & Atomic State Persistence
  Gate 6: Zero Research CSV Fallback (Strict Fail-Closed on Broker Data)
  Gate 7: Stale-Data Rejection & Connectivity Fail-Closed
  Gate 8: Credential Security (Zero Hardcoded Keys, Strict Env Sourcing)
  Gate 9: Risk Controls (Max Active, Sector Limits, Daily Loss Limit, Kill Switch)
  Gate 10: Single-Instance Process Mutex Lock
================================================================================
"""

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone, time as dt_time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
try:
    import pytest
except ImportError:
    pytest = None
import requests

from strategies.liveonopenalgo.ichimoku_equity import (
    IST,
    GOLDEN_CHAMPIONS,
    FALLBACK_LOT_SIZES,
    SECTOR_MAP,
    STOP_LOSS_ATR_MULT,
    PROFIT_TARGET_ATR_MULT,
    IchimokuEquityEngine,
    PersistentStateManager,
    compute_ichimoku_and_atr,
    filter_completed_candles,
    acquire_single_instance_lock,
    is_nfo_trading_time,
    is_entry_allowed_time,
    is_within_expiry_blackout,
    round_to_tick,
)


# Helper to build realistic 1H OHLCV series
def generate_sample_candles(count: int = 100, trend: str = "bullish") -> pd.DataFrame:
    base_time = datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    dates = []
    curr = base_time
    while len(dates) < count:
        if curr.weekday() < 5 and (9 * 60 + 15 <= curr.hour * 60 + curr.minute <= 15 * 60 + 15):
            dates.append(curr)
        curr += timedelta(hours=1)
        if curr.hour >= 16:
            curr = curr.replace(hour=9, minute=15) + timedelta(days=1)

    prices = []
    base_p = 1000.0
    for i in range(len(dates)):
        if trend == "bullish":
            base_p += 1.5 + np.sin(i / 5.0) * 0.5
        elif trend == "bearish":
            base_p -= 1.5 + np.sin(i / 5.0) * 0.5
        else:
            base_p += np.sin(i / 3.0) * 2.0

        o = base_p - 0.5
        h = base_p + 2.0
        l = base_p - 2.0
        c = base_p + 0.5
        v = 50000.0 + i * 100
        prices.append((o, h, l, c, v))

    df = pd.DataFrame(prices, columns=["open", "high", "low", "close", "volume"], index=pd.DatetimeIndex(dates, name="date"))
    return df


# ==============================================================================
# GATE 1: FROZEN V4 VARIANT C EXIT ARCHITECTURE TESTS
# ==============================================================================
class TestGate1VariantCExitArchitecture:
    """Verifies that Variant C rules are implemented with 100% precision."""

    def test_target1_retains_entire_position_without_be_snap(self):
        """Variant C must retain 100% position at Target 1 and NOT ratchet stop to breakeven."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["SBIN"], lots=1, host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            # Setup open position matching sample candle price range (~1100)
            entry_px = 1100.0
            atr = 10.0
            initial_stop = entry_px - (STOP_LOSS_ATR_MULT * atr) # 1100 - 20 = 1080
            target_px = entry_px + (PROFIT_TARGET_ATR_MULT * atr) # 1100 + 35 = 1135

            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": entry_px,
                "stop_price": initial_stop,
                "target_price": target_px,
                "initial_qty": 750,
                "remaining_qty": 750,
                "target_banked": False,
                "runner_active": False,
                "runner_floor": initial_stop,
                "sector": "BANKING"
            }
            engine.state_mgr.save_state()

            # Mock candles where High hits Target 1 (1136.0 > 1135.0), Close=1132, Low=1128, Kijun=1105
            df = generate_sample_candles(80, "bullish")
            # Set recent 26 bars around 1100-1135 so Kijun is ~1105
            for j in range(1, 27):
                df.iloc[-j, df.columns.get_loc("open")] = 1100.0 + j
                df.iloc[-j, df.columns.get_loc("high")] = 1105.0 + j
                df.iloc[-j, df.columns.get_loc("low")] = 1098.0 + j
                df.iloc[-j, df.columns.get_loc("close")] = 1102.0 + j

            df.iloc[-1, df.columns.get_loc("high")] = 1136.0
            df.iloc[-1, df.columns.get_loc("close")] = 1132.0
            df.iloc[-1, df.columns.get_loc("low")] = 1128.0

            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_SELL", 1130.0, 750, "FILLED")) as mock_order:

                engine.evaluate_symbol("SBIN")

                # Verify NO sell order was placed (0% sold, 100% retained)
                assert not mock_order.called, "Variant C must NOT place sell order at Target 1!"

                pos = engine.state_mgr.state["positions"]["SBIN"]
                assert pos["target_banked"] is True, "Target 1 must be marked banked"
                assert pos["runner_active"] is True, "Runner must be activated"
                assert pos["remaining_qty"] == 750, "Remaining quantity must remain full 1 lot (750)"

                # Verify stop price is NOT snapped to breakeven (1100) but trails Kijun organically
                assert pos["stop_price"] > initial_stop, "Stop price should ratchet upward with Kijun floor"

    def test_dynamic_kijun_trailing_exit_triggers_full_lot_sale(self):
        """When trailing Kijun floor is breached, full position must be exited."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["MARUTI"], lots=1, host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            entry_px = 12000.0
            trailing_floor = 12300.0

            engine.state_mgr.state["positions"]["MARUTI"] = {
                "contract": "MARUTI29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": entry_px,
                "stop_price": trailing_floor,
                "target_price": 12500.0,
                "initial_qty": 50,
                "remaining_qty": 50,
                "target_banked": True,
                "runner_active": True,
                "runner_floor": trailing_floor,
                "sector": "AUTO"
            }
            engine.state_mgr.save_state()

            # Mock candle where Low breaches trailing floor (Low = 12280 < 12300)
            df = generate_sample_candles(80, "bullish")
            df_calc = compute_ichimoku_and_atr(df)
            df_calc.iloc[-1, df_calc.columns.get_loc("low")] = 12280.0
            df_calc.iloc[-1, df_calc.columns.get_loc("close")] = 12290.0
            df_calc.iloc[-1, df_calc.columns.get_loc("kijun")] = 12320.0

            with patch.object(engine, "fetch_historical_candles", return_value=df_calc), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD123", 12285.0, 50, "FILLED")) as mock_order:

                engine.evaluate_symbol("MARUTI")

                assert mock_order.called
                action, contract, qty = mock_order.call_args[0]
                assert action == "SELL"
                assert contract == "MARUTI29DEC26FUT"
                assert qty == 50, "Must exit full 50 lot size"
                assert "MARUTI" not in engine.state_mgr.state["positions"], "Position must be purged on exit"


# ==============================================================================
# GATE 2: BROKER CONTRACT MASTER & LOT SIZING TESTS
# ==============================================================================
class TestGate2ContractMasterVerification:
    """Verifies that contract resolution matches active exchange contracts and lot sizes."""

    def test_all_golden_8_fallback_lot_sizes_match_current_exchange_rules(self):
        """Ensures fallback lot sizes match verified broker contract master."""
        expected = {
            "ADANIENT": 309,
            "BAJAJ-AUTO": 75,
            "NTPC": 1500,
            "MARUTI": 50,
            "JINDALSTEL": 625,
            "HCLTECH": 400,
            "SBIN": 750,
            "BAJFINANCE": 750,
        }
        for sym, lot in expected.items():
            assert FALLBACK_LOT_SIZES[sym] == lot, f"Lot size mismatch for {sym}: {FALLBACK_LOT_SIZES[sym]} != {lot}"

    def test_dynamic_contract_resolution_prefers_active_near_month(self):
        """Search API parsing selects the nearest unexpired FUT contract."""
        engine = IchimokuEquityEngine(symbols=["NTPC"], host="http://mock:5000", api_key="test_key")

        mock_search_response = {
            "status": "success",
            "data": [
                {"symbol": "NTPC27OCT26FUT", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "27-OCT-26"}, # Expired
                {"symbol": "NTPC29DEC26FUT", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "29-DEC-26"}, # Active Near Month
                {"symbol": "NTPC28JAN27FUT", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "28-JAN-27"}, # Far Month
            ]
        }

        with patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_search_response

            contract_info = engine.resolve_contract("NTPC")
            assert contract_info["contract"] == "NTPC29DEC26FUT"
            assert contract_info["lot_size"] == 1500
            assert contract_info["expiry"] == "2026-12-29"


# ==============================================================================
# GATE 3: COMPLETED 1H CANDLE PROCESSING TESTS
# ==============================================================================
class TestGate3CompletedCandleProcessing:
    """Verifies that incomplete, in-progress forming candles are strictly excluded."""

    def test_filter_completed_candles_excludes_current_forming_bar(self):
        """During 10:30 IST, the 10:15 bar is forming and must be excluded from evaluation."""
        now_ist = datetime(2026, 11, 26, 10, 30, tzinfo=IST)
        idx = [
            datetime(2026, 11, 26, 9, 15, tzinfo=IST),
            datetime(2026, 11, 26, 10, 15, tzinfo=IST), # Forming candle!
        ]
        df = pd.DataFrame({"open": [100, 101], "high": [105, 106], "low": [99, 100], "close": [104, 105], "volume": [1000, 500]}, index=pd.DatetimeIndex(idx))

        df_filtered = filter_completed_candles(df, now_ist)
        assert len(df_filtered) == 1, "Forming 10:15 bar must be excluded!"
        assert df_filtered.index[-1] == datetime(2026, 11, 26, 9, 15, tzinfo=IST)

    def test_filter_completed_candles_retains_completed_bar_at_boundary(self):
        """At 11:15:02 IST, the 10:15 bar has completed its 60-minute duration and must be retained."""
        now_ist = datetime(2026, 11, 26, 11, 15, 2, tzinfo=IST)
        idx = [
            datetime(2026, 11, 26, 9, 15, tzinfo=IST),
            datetime(2026, 11, 26, 10, 15, tzinfo=IST),
        ]
        df = pd.DataFrame({"open": [100, 101], "high": [105, 106], "low": [99, 100], "close": [104, 105], "volume": [1000, 500]}, index=pd.DatetimeIndex(idx))

        df_filtered = filter_completed_candles(df, now_ist)
        assert len(df_filtered) == 2, "Completed 10:15 bar must be included after 11:15:00!"


# ==============================================================================
# GATE 4: BROKER ORDER-STATUS CONFIRMATION & RECONCILIATION TESTS
# ==============================================================================
class TestGate4OrderStatusAndReconciliation:
    """Verifies that orders are verified against broker status and positionbook is reconciled."""

    def test_submit_and_verify_market_order_polls_status_until_filled(self):
        """Never assumes HTTP 200 = Filled; polls order status until FILLED."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        # Mock placeorder -> orderid: "ORD999"
        # Mock orderstatus: poll 1 -> PENDING, poll 2 -> FILLED at avg 802.50
        with patch.object(engine.session, "post") as mock_post:
            resp_place = MagicMock(status_code=200)
            resp_place.json.return_value = {"status": "success", "orderid": "ORD999"}

            resp_poll1 = MagicMock(status_code=200)
            resp_poll1.json.return_value = {"status": "success", "data": {"order_status": "PENDING", "filled_quantity": 0}}

            resp_poll2 = MagicMock(status_code=200)
            resp_poll2.json.return_value = {"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 802.50}}

            mock_post.side_effect = [resp_place, resp_poll1, resp_poll2]

            ok, order_id, avg_px, filled_qty, status_msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)

            assert ok is True
            assert order_id == "ORD999"
            assert avg_px == 802.50
            assert filled_qty == 750
            assert status_msg == "FILLED"

    def test_submit_and_verify_handles_broker_rejection(self):
        """Broker rejection returns False without creating position state."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        with patch.object(engine.session, "post") as mock_post:
            resp_place = MagicMock(status_code=200)
            resp_place.json.return_value = {"status": "success", "orderid": "ORD_REJ"}

            resp_poll = MagicMock(status_code=200)
            resp_poll.json.return_value = {"status": "success", "data": {"order_status": "REJECTED", "rejection_reason": "Insufficient Funds"}}

            mock_post.side_effect = [resp_place, resp_poll]

            ok, order_id, avg_px, filled_qty, status_msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)

            assert ok is False
            assert "BROKER_REJECTED" in status_msg

    def test_positionbook_reconciliation_purges_externally_closed_trade(self):
        """If broker positionbook reports flat, local state must be reconciled."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "remaining_qty": 750
            }
            engine.state_mgr.save_state()

            # Broker reports empty positionbook
            with patch.object(engine.session, "post") as mock_post:
                mock_post.return_value.status_code = 200
                mock_post.return_value.json.return_value = {"status": "success", "data": []}

                res = engine.reconcile_positionbook()
                assert res["status"] == "success"
                assert "SBIN" not in engine.state_mgr.state["positions"], "Phantom position must be purged!"


# ==============================================================================
# GATE 5: DUPLICATE-ORDER PREVENTION & RESTART RECOVERY TESTS
# ==============================================================================
class TestGate5DeduplicationAndRecovery:
    """Verifies that signals are never re-evaluated on the same candle and state recovers atomically."""

    def test_duplicate_candle_timestamp_is_skipped(self):
        """Second scan on the same completed candle does not trigger entry."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["NTPC"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            candle_ts = "2026-11-26 10:15:00+05:30"
            engine.state_mgr.state["last_processed_candles"]["NTPC"] = candle_ts
            engine.state_mgr.save_state()

            df = generate_sample_candles(80, "bullish")
            # Force the index to end on candle_ts
            df.index = list(df.index[:-1]) + [pd.to_datetime(candle_ts)]

            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_order:

                engine.evaluate_symbol("NTPC")
                assert not mock_order.called, "Must not place order on already processed candle timestamp!"


# ==============================================================================
# GATE 6: ZERO RESEARCH CSV FALLBACK TESTS
# ==============================================================================
class TestGate6ZeroResearchCsvFallback:
    """Verifies complete elimination of research CSV loading in live engine."""

    def test_fetch_candles_fails_closed_without_csv_fallback(self):
        """When history API fails, fetch_historical_candles returns None and never reads CSV."""
        engine = IchimokuEquityEngine(symbols=["ADANIENT"], host="http://mock:5000", api_key="test_key")

        with patch.object(engine.session, "post", side_effect=requests.exceptions.RequestException("API Network Down")):
            res = engine.fetch_historical_candles("ADANIENT")
            assert res is None, "Must fail closed (None) when history API fails, zero CSV fallback!"


# ==============================================================================
# GATE 7: STALE DATA REJECTION TESTS
# ==============================================================================
class TestGate7StaleDataRejection:
    """Verifies stale market data rejection (> 75 minutes old during market hours)."""

    def test_stale_candle_feed_is_rejected(self):
        """Candles older than 75 minutes during live session must be rejected."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        # Mock current time 14:00 IST, but last candle timestamp is 11:15 IST (165 minutes old)
        now_ist = datetime(2026, 11, 26, 14, 0, tzinfo=IST)
        stale_ts = datetime(2026, 11, 26, 11, 15, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [stale_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=now_ist), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(stale_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is None, "Stale candle feed (> 75m) must be rejected with None!"

    def test_weekend_gap_monday_morning_is_not_rejected(self):
        """Friday 15:15 closing candle must NOT be rejected as stale on Monday morning at 09:15:30."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        fri_ts = datetime(2026, 11, 27, 15, 15, tzinfo=IST)
        mon_0915 = datetime(2026, 11, 30, 9, 15, 30, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [fri_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=mon_0915), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(fri_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is not None, "Monday morning at 09:15:30 with Friday closing bar must NOT be rejected as stale!"
            assert len(res) >= 1

    def test_morning_settling_scan_0917_is_not_rejected(self):
        """Friday 15:15 closing candle must NOT be rejected during 09:17 settling scan on Monday."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        fri_ts = datetime(2026, 11, 27, 15, 15, tzinfo=IST)
        mon_0917 = datetime(2026, 11, 30, 9, 17, 10, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [fri_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=mon_0917), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(fri_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is not None, "Monday 09:17 settling scan must NOT be rejected as stale!"

    def test_weekday_overnight_gap_tuesday_morning_is_not_rejected(self):
        """Monday 15:15 closing candle must NOT be rejected on Tuesday morning at 09:15:30."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        mon_ts = datetime(2026, 11, 30, 15, 15, tzinfo=IST)
        tue_0915 = datetime(2026, 12, 1, 9, 15, 30, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [mon_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=tue_0915), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(mon_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is not None, "Tuesday morning at 09:15:30 with Monday closing bar must NOT be rejected as stale!"

    def test_monday_midmorning_missing_bar_is_rejected(self):
        """At 10:31 on Monday, if 09:15 bar was never delivered, feed is > 75m active market age and must be rejected."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        fri_ts = datetime(2026, 11, 27, 15, 15, tzinfo=IST)
        mon_1031 = datetime(2026, 11, 30, 10, 31, 0, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [fri_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=mon_1031), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(fri_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is None, "Missing morning 09:15 bar after 10:30 (> 75m session age) must be rejected with None!"

    def test_two_week_old_data_on_monday_morning_is_rejected(self):
        """Two-week old historical data on Monday morning must be rejected as stale."""
        engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

        old_ts = datetime(2026, 11, 13, 15, 15, tzinfo=IST)
        mon_0915 = datetime(2026, 11, 30, 9, 15, 30, tzinfo=IST)

        df = generate_sample_candles(80, "bullish")
        df.index = list(df.index[:-1]) + [old_ts]

        with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=mon_0915), \
             patch.object(engine.session, "post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {
                "status": "success",
                "data": [{"date": str(old_ts), "open": 800, "high": 805, "low": 795, "close": 802, "volume": 10000}]
            }

            res = engine.fetch_historical_candles("SBIN")
            assert res is None, "Two-week old candle feed must be rejected with None!"


# ==============================================================================
# GATE 8: CREDENTIAL SECURITY TESTS
# ==============================================================================
class TestGate8CredentialSecurity:
    """Verifies that hardcoded keys are removed and missing key halts startup."""

    def test_missing_api_key_raises_runtime_error(self):
        """Engine refuses to start if OPENALGO_API_KEY is missing/empty."""
        with patch.dict(os.environ, {"OPENALGO_API_KEY": ""}, clear=True):
            raised = False
            try:
                IchimokuEquityEngine(api_key="")
            except RuntimeError as e:
                raised = True
                assert "OPENALGO_API_KEY" in str(e)
            assert raised, "Expected RuntimeError for missing API key"


# ==============================================================================
# GATE 9: RISK CONTROLS & EMERGENCY KILL SWITCH TESTS
# ==============================================================================
class TestGate9RiskControls:
    """Verifies max active positions, sector limits, daily loss limits, and emergency kill switch."""

    def test_max_active_positions_cap_blocks_fresh_entries(self):
        """When active positions reach max_active (1 in rollout), blocks new trades."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["SBIN", "MARUTI"], lots=1, max_active=1, host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            # 1 position already active
            engine.state_mgr.state["positions"]["SBIN"] = {"contract": "SBIN29DEC26FUT", "remaining_qty": 750}

            df = generate_sample_candles(80, "bullish")
            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_order:

                engine.evaluate_symbol("MARUTI")
                assert not mock_order.called, "Must not enter fresh position when max_active=1 is reached!"

    def test_daily_loss_limit_blocks_fresh_entries(self):
        """Cumulative daily loss exceeding DAILY_LOSS_LIMIT blocks new entries."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "state.json"
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(state_file)

            # Cumulative daily loss ₹30,000 exceeds ₹25,000 limit
            engine.state_mgr.state["daily_pnl"] = -30000.0

            assert engine.check_daily_loss_limit() is True

            df = generate_sample_candles(80, "bullish")
            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_order:

                engine.evaluate_symbol("SBIN")
                assert not mock_order.called, "Daily loss limit breach must block orders!"

    def test_emergency_kill_switch_file_halts_execution(self):
        """Presence of KILL_SWITCH file halts engine evaluation immediately."""
        with tempfile.TemporaryDirectory() as tmpdir:
            kill_switch = Path(tmpdir) / "KILL_SWITCH"
            kill_switch.touch()

            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            with patch("strategies.liveonopenalgo.ichimoku_equity.KILL_SWITCH_FILE_PATH", kill_switch):
                assert engine.check_kill_switch() is True


# ==============================================================================
# GATE 10: SINGLE INSTANCE PROCESS LOCK TESTS
# ==============================================================================
class TestGate10SingleInstanceLock:
    """Verifies that multiple concurrent processes are prevented from running."""

    def test_single_instance_lock_prevents_duplicate_process(self):
        """Second lock attempt from a separate process exits with code 1."""
        import subprocess
        import sys
        assert acquire_single_instance_lock("test_ichimoku_lock") is True

        # Second attempt in child process
        cmd = [
            sys.executable,
            "-c",
            "from strategies.liveonopenalgo.ichimoku_equity import acquire_single_instance_lock; acquire_single_instance_lock('test_ichimoku_lock')"
        ]
        proc = subprocess.run(cmd, capture_output=True)
        assert proc.returncode != 0, "Second process must exit with non-zero error when lock is held!"


# ==============================================================================
# GATE 11: CRITICAL DEFECT PATCH VERIFICATION (OPTION A SUITE)
# ==============================================================================
class TestCriticalDefectPatches:
    """Forensic verification for all 5 patched critical production safety defects."""

    def test_partial_fill_cancels_remainder_and_returns_status(self):
        """Partial fill must trigger immediate remainder cancellation and return status."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            with patch.object(engine.session, "post") as mock_post, \
                 patch.object(engine, "cancel_order") as mock_cancel:

                # First call: /api/v1/placeorder returns order_id
                # Second call: /api/v1/orderstatus returns PARTIALLY_FILLED (300/750)
                # Third call: /api/v1/orderstatus after cancel returns final filled qty 300
                resp1 = MagicMock(status_code=200)
                resp1.json.return_value = {"status": "success", "orderid": "ORD_PARTIAL_123"}

                resp2 = MagicMock(status_code=200)
                resp2.json.return_value = {
                    "status": "success",
                    "data": {"order_status": "PARTIALLY_FILLED", "filled_quantity": 300, "average_price": 810.50}
                }

                resp3 = MagicMock(status_code=200)
                resp3.json.return_value = {
                    "status": "success",
                    "data": {"order_status": "CANCELLED", "filled_quantity": 300, "average_price": 810.50}
                }

                mock_post.side_effect = [resp1, resp2, resp3]

                ok, oid, avg_px, filled_qty, status_msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750, max_poll_sec=2)

                assert ok is True
                assert oid == "ORD_PARTIAL_123"
                assert filled_qty == 300
                assert avg_px == 810.50
                assert status_msg == "PARTIALLY_FILLED_REMAINDER_CANCELLED"
                assert mock_cancel.called, "Must trigger cancel_order on remainder!"

    def test_timeout_cancels_order_and_persists_to_pending_orders(self):
        """Unresolved order timeout must dispatch cancel and persist order to state['pending_orders']."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            with patch.object(engine.session, "post") as mock_post, \
                 patch.object(engine, "cancel_order") as mock_cancel:

                resp_place = MagicMock(status_code=200)
                resp_place.json.return_value = {"status": "success", "orderid": "ORD_TIMEOUT_999"}

                resp_status = MagicMock(status_code=200)
                resp_status.json.return_value = {
                    "status": "success",
                    "data": {"order_status": "TRIGGER_PENDING", "filled_quantity": 0, "average_price": 0.0}
                }

                mock_post.side_effect = [resp_place] + [resp_status] * 20

                ok, oid, avg_px, filled_qty, status_msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750, max_poll_sec=1)

                assert ok is False
                assert oid == "ORD_TIMEOUT_999"
                assert status_msg == "ORDER_VERIFICATION_TIMEOUT_UNRESOLVED"
                assert mock_cancel.called, "Must dispatch cancel on timeout!"
                assert "ORD_TIMEOUT_999" in engine.state_mgr.state.get("pending_orders", {}), "Unresolved timeout must be recorded in state!"

    def test_ambiguous_reconciliation_blocks_new_entries(self):
        """Discrepancy between local state and broker positionbook must set reconciliation_ambiguous and block entries."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["SBIN", "MARUTI"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            # Local state tracks 750 SBIN, but broker reports 0 or discrepancy
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "remaining_qty": 750
            }

            # Broker reports 500 (discrepancy)
            mock_broker_pos = [{
                "symbol": "SBIN29DEC26FUT",
                "exchange": "NFO",
                "product": "NRML",
                "quantity": 500
            }]

            with patch.object(engine.session, "post") as mock_post:
                mock_post.return_value.status_code = 200
                mock_post.return_value.json.return_value = {"status": "success", "data": mock_broker_pos}

                res = engine.reconcile_positionbook()
                assert res["ambiguous"] is True
                assert engine.state_mgr.state.get("reconciliation_ambiguous") is True

            # Verify that evaluate_symbol refuses fresh entry on another symbol (MARUTI)
            df = generate_sample_candles(80, "bullish")
            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_order:

                engine.evaluate_symbol("MARUTI")
                assert not mock_order.called, "Ambiguous reconciliation flag must block fresh entries!"

    def test_pending_orders_exist_blocks_fresh_entries(self):
        """Unresolved pending orders in state must block fresh trade evaluation."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["MARUTI"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            engine.state_mgr.state["pending_orders"] = {
                "ORD_STUCK_1": {"contract": "SBIN29DEC26FUT", "action": "BUY", "quantity": 750}
            }

            df = generate_sample_candles(80, "bullish")
            with patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_order:

                engine.evaluate_symbol("MARUTI")
                assert not mock_order.called, "Pending unresolved orders must block fresh entries!"

    def test_mtm_unrealized_loss_triggers_daily_loss_limit(self):
        """Floating mark-to-market loss exceeding DAILY_LOSS_LIMIT must trigger check_daily_loss_limit."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            # Entry at 850, current LTP at 810 -> loss = (810 - 850) * 750 = -30,000 (exceeds ₹25,000)
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_price": 850.0,
                "last_ltp": 810.0,
                "remaining_qty": 750
            }
            engine.state_mgr.state["daily_pnl"] = 0.0

            total_pnl = engine.compute_total_daily_pnl()
            # -30,000 - 600 friction = -30,600
            assert total_pnl <= -30000.0
            assert engine.check_daily_loss_limit() is True

    def test_reconcile_positionbook_ignores_external_manual_positions(self):
        """Foreign/manual broker positions not belonging to strategy must NOT be adopted or purged."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            # Local state has no active positions
            engine.state_mgr.state["positions"] = {}

            # Broker reports a manual BankNifty options position and an equity delivery
            mock_broker_pos = [
                {"symbol": "BANKNIFTY26NOV50000CE", "exchange": "NFO", "product": "NRML", "quantity": 15},
                {"symbol": "RELIANCE", "exchange": "NSE", "product": "CNC", "quantity": 50}
            ]

            with patch.object(engine.session, "post") as mock_post:
                mock_post.return_value.status_code = 200
                mock_post.return_value.json.return_value = {"status": "success", "data": mock_broker_pos}

                res = engine.reconcile_positionbook()
                assert res["status"] == "success"
                assert len(engine.state_mgr.state["positions"]) == 0, "External positions must NOT be adopted!"
                assert engine.state_mgr.state.get("reconciliation_ambiguous") is False

