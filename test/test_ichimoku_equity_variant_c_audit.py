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

import strategies.liveonopenalgo.ichimoku_equity as ichimoku_mod
from strategies.liveonopenalgo.ichimoku_equity import (
    IST,
    GOLDEN_CHAMPIONS,
    SECTOR_MAP,
    STOP_LOSS_ATR_MULT,
    PROFIT_TARGET_ATR_MULT,
    MANUAL_EXIT_CLASSIFICATION,
    STRATEGY_EXIT_CLASSIFICATION,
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
    """Verifies that contract resolution matches active exchange contracts and lot sizes without hardcoded fallbacks."""

    def test_no_hardcoded_fallback_lot_sizes_or_contracts_used(self):
        """Hardcoded FALLBACK_LOT_SIZES and fallback 29DEC26FUT contracts must not exist in live execution."""
        assert not hasattr(ichimoku_mod, "FALLBACK_LOT_SIZES")
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["NTPC"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")
            with patch.object(engine.session, "post", side_effect=requests.exceptions.Timeout("Search down")):
                assert engine.resolve_contract("NTPC") is None

    def test_dynamic_contract_resolution_prefers_active_near_month(self):
        """Search API parsing selects nearest unexpired FUT contract and validates via /api/v1/symbol."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = IchimokuEquityEngine(symbols=["NTPC"], host="http://mock:5000", api_key="test_key")
            engine.state_mgr = PersistentStateManager(Path(tmpdir) / "state.json")

            mock_search_response = {
                "status": "success",
                "data": [
                    {"symbol": "NTPC27OCT26FUT", "exchange": "NFO", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "27-OCT-26"},
                    {"symbol": "NTPC29DEC26FUT", "exchange": "NFO", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "29-DEC-26"},
                    {"symbol": "NTPC28JAN27FUT", "exchange": "NFO", "instrumenttype": "FUT", "lotsize": 1500, "expiry": "28-JAN-27"},
                ],
            }
            mock_symbol_response = {
                "status": "success",
                "data": {
                    "symbol": "NTPC29DEC26FUT",
                    "exchange": "NFO",
                    "instrumenttype": "FUT",
                    "lotsize": 1500,
                    "tick_size": 0.05,
                    "expiry": "29-DEC-26",
                },
            }

            resp_search = MagicMock(status_code=200)
            resp_search.json.return_value = mock_search_response
            resp_symbol = MagicMock(status_code=200)
            resp_symbol.json.return_value = mock_symbol_response

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=datetime(2026, 11, 20, 10, 0, tzinfo=IST)), \
                 patch.object(engine.session, "post", side_effect=[resp_search, resp_symbol]):
                contract_info = engine.resolve_contract("NTPC")
                assert contract_info is not None
                assert contract_info["contract"] == "NTPC29DEC26FUT"
                assert contract_info["exchange"] == "NFO"
                assert contract_info["instrument_type"] == "FUT"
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


# ==============================================================================
# GATE 12: FORENSIC SAFETY AUDIT MANDATORY TEST CASES (12 CASES)
# ==============================================================================
def _make_valid_daily_and_1h_bullish_df(count: int = 850) -> pd.DataFrame:
    """Builds ~120+ trading days of 1H bars in a sustained uptrend so Daily Cloud, Chikou,
    Tenkan/Kijun, RVOL, and Candle Quality Filter all compute cleanly without NaN."""
    base_time = datetime(2026, 5, 1, 9, 15, tzinfo=IST)
    dates = []
    curr = base_time
    while len(dates) < count:
        if curr.weekday() < 5 and (9 * 60 + 15 <= curr.hour * 60 + curr.minute <= 15 * 60 + 15):
            dates.append(curr)
        curr += timedelta(hours=1)
        if curr.hour >= 16:
            curr = curr.replace(hour=9, minute=15) + timedelta(days=1)

    rows = []
    px = 500.0
    for _ in range(len(dates)):
        px += 1.0
        rows.append((px - 0.5, px + 2.0, px - 1.5, px + 1.2, 50000.0))
    rows[-1] = (px - 0.5, px + 3.0, px - 1.0, px + 2.5, 80000.0)
    return pd.DataFrame(
        rows,
        columns=["open", "high", "low", "close", "volume"],
        index=pd.DatetimeIndex(dates, name="date"),
    )


def _new_isolated_engine(tmpdir: str, symbols=None, cached_date: str = "2026-11-20") -> IchimokuEquityEngine:
    state_path = Path(tmpdir) / "state.json"
    with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
        engine = IchimokuEquityEngine(
            symbols=symbols or ["SBIN"],
            lots=1,
            max_active=1,
            host="http://mock:5000",
            api_key="test_key",
        )
    engine.state_mgr = PersistentStateManager(state_path)
    engine.contract_cache["SBIN"] = {
        "contract": "SBIN29DEC26FUT",
        "exchange": "NFO",
        "instrument_type": "FUT",
        "lot_size": 750,
        "tick_size": 0.05,
        "expiry": "2026-12-29",
        "cached_date": cached_date,
    }
    return engine


def _make_json_resp(payload: dict, status_code: int = 200) -> MagicMock:
    m = MagicMock(status_code=status_code)
    m.json.return_value = payload
    m.text = json.dumps(payload)
    return m


class TestForensicSafetyAuditCases:
    """Comprehensive verification for all 12 mandatory forensic safety audit scenarios."""

    # 1. Normal strategy entry and exit
    def test_case_01_normal_strategy_entry_and_exit_recorded_without_manual_lock(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            df = _make_valid_daily_and_1h_bullish_df(850)
            last_dt = df.index[-1].to_pydatetime()
            eval_dt = last_dt + timedelta(hours=1)
            engine = _new_isolated_engine(tmpdir, cached_date=eval_dt.strftime("%Y-%m-%d"))

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_BUY_1", 1350.0, 750, "FILLED")) as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert mock_buy.call_count == 1
                assert "SBIN" in engine.state_mgr.state["positions"]
                assert engine.state_mgr.state["positions"]["SBIN"]["remaining_qty"] == 750

            # Structural reversal exit on next completed candle
            next_ts = df.index[-1] + timedelta(hours=1)
            df_exit = pd.concat([
                df,
                pd.DataFrame(
                    [{"open": 1340.0, "high": 1342.0, "low": 980.0, "close": 990.0, "volume": 90000.0}],
                    index=pd.DatetimeIndex([next_ts], name="date"),
                ),
            ])
            exit_eval_dt = next_ts.to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = exit_eval_dt.strftime("%Y-%m-%d")

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=exit_eval_dt), \
                 patch.object(engine, "fetch_historical_candles", return_value=df_exit), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_SELL_1", 990.0, 750, "FILLED")) as mock_sell:
                engine.evaluate_symbol("SBIN")
                assert mock_sell.call_count == 1
                assert "SBIN" not in engine.state_mgr.state["positions"]
                assert len(engine.state_mgr.state["trade_history"]) == 1
                rec = engine.state_mgr.state["trade_history"][0]
                assert rec["exit_classification"] == STRATEGY_EXIT_CLASSIFICATION
                assert rec["quantity"] == 750
                assert "SBIN" not in engine.state_mgr.state["manual_exit_locks"]

            # Next reconciliation with flat broker must NOT reclassify as manual exit
            with patch.object(engine.session, "post", side_effect=[
                _make_json_resp({"status": "success", "data": []}),
            ]):
                res = engine.reconcile_positionbook()
                assert res["status"] == "success"
                assert "SBIN" not in engine.state_mgr.state["manual_exit_locks"]

    # 2. Manual square-off through FYERS terminal/mobile
    def test_case_02_manual_square_off_fyers_terminal_classified_and_locked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            now_ist = datetime(2026, 11, 20, 11, 20, tzinfo=IST)
            engine = _new_isolated_engine(tmpdir, cached_date="2026-11-20")
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": 800.0,
                "stop_price": 780.0,
                "target_price": 835.0,
                "initial_qty": 750,
                "remaining_qty": 750,
                "order_id": "ORD_BUY_FYERS",
            }
            engine.state_mgr.state["last_processed_candles"]["SBIN"] = "2026-11-20 09:15:00+05:30"
            engine.state_mgr.save_state()

            # Positionbook flat; orderbook shows unattributed external SELL from FYERS; attributed shows no strategy leg
            pb_resp = _make_json_resp({"status": "success", "data": []})
            ob_resp = _make_json_resp({
                "status": "success",
                "data": {"orders": [{"orderid": "FYERS_EXT_1", "symbol": "SBIN29DEC26FUT", "exchange": "NFO", "action": "SELL", "order_status": "COMPLETE", "strategy": ""}]},
            })
            attr_resp = _make_json_resp({"status": "success", "data": {"positions": [], "closed_positions": []}})

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=now_ist), \
                 patch.object(engine.session, "post", side_effect=[pb_resp, ob_resp, attr_resp]):
                res = engine.reconcile_positionbook()
                assert res["status"] == "success"
                assert "SBIN" not in engine.state_mgr.state["positions"]
                lock = engine.state_mgr.state["manual_exit_locks"]["SBIN"]
                assert lock["exit_classification"] == MANUAL_EXIT_CLASSIFICATION
                assert lock["exit_source"] == "FYERS_TERMINAL_OR_EXTERNAL"
                assert lock["contract"] == "SBIN29DEC26FUT"
                assert lock["previous_qty"] == 750
                assert lock["detected_time"] == now_ist.isoformat()
                assert len(engine.state_mgr.state["manual_exit_events"]) == 1

    # 3. Manual square-off through OpenAlgo UI (https://vikashiname.in)
    def test_case_03_manual_square_off_openalgo_ui_classified_and_locked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            now_ist = datetime(2026, 11, 20, 12, 20, tzinfo=IST)
            engine = _new_isolated_engine(tmpdir, cached_date="2026-11-20")
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": 800.0,
                "stop_price": 780.0,
                "target_price": 835.0,
                "initial_qty": 750,
                "remaining_qty": 750,
                "order_id": "ORD_BUY_UI",
            }
            engine.state_mgr.save_state()

            pb_resp = _make_json_resp({"status": "success", "data": []})
            ob_resp = _make_json_resp({
                "status": "success",
                "data": {"orders": [{"orderid": "UI_ORD_1", "symbol": "SBIN29DEC26FUT", "exchange": "NFO", "action": "SELL", "order_status": "COMPLETE", "strategy": "UI Exit Position"}]},
            })
            attr_resp = _make_json_resp({
                "status": "success",
                "data": {
                    "positions": [],
                    "closed_positions": [{"symbol": "SBIN29DEC26FUT", "strategy": "UI Exit Position", "exit_reason": "UI"}],
                },
            })

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=now_ist), \
                 patch.object(engine.session, "post", side_effect=[pb_resp, ob_resp, attr_resp]):
                res = engine.reconcile_positionbook()
                assert res["status"] == "success"
                lock = engine.state_mgr.state["manual_exit_locks"]["SBIN"]
                assert lock["exit_classification"] == MANUAL_EXIT_CLASSIFICATION
                assert lock["exit_source"] == "OPENALGO_UI"
                assert lock["previous_qty"] == 750
                assert lock["status"] == "LOCKED"

    # 4. Manual exit while previous buy signal remains valid
    def test_case_04_manual_exit_blocks_reentry_while_original_signal_valid(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            df = _make_valid_daily_and_1h_bullish_df(850)
            t0 = df.index[-3]
            t1 = df.index[-2]
            t2 = df.index[-1]
            exit_detect_dt = t0.to_pydatetime() + timedelta(minutes=30)

            engine = _new_isolated_engine(tmpdir, cached_date=t2.strftime("%Y-%m-%d"))
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": t0.isoformat(),
                "entry_price": float(df.loc[t0, "close"]),
                "stop_price": 1200.0,
                "target_price": 1500.0,
                "initial_qty": 750,
                "remaining_qty": 750,
            }
            engine.state_mgr.state["last_processed_candles"]["SBIN"] = str(t0)
            engine.state_mgr.save_state()

            # Manual exit detected after t0
            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=exit_detect_dt), \
                 patch.object(engine.session, "post", side_effect=[
                     _make_json_resp({"status": "success", "data": []}),
                     _make_json_resp({"status": "success", "data": {"orders": []}}),
                     _make_json_resp({"status": "success", "data": {"positions": []}}),
                 ]):
                engine.reconcile_positionbook()

            # Next completed candles t1 and t2 remain strongly bullish -> MUST NOT re-enter
            for idx_bar in (t1, t2):
                df_slice = df.loc[:idx_bar].copy()
                eval_dt = idx_bar.to_pydatetime() + timedelta(hours=1)
                engine.contract_cache["SBIN"]["cached_date"] = eval_dt.strftime("%Y-%m-%d")
                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                     patch.object(engine, "fetch_historical_candles", return_value=df_slice), \
                     patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                    engine.evaluate_symbol("SBIN")
                    assert not mock_buy.called, f"Must not re-enter on {idx_bar} while prior signal remains valid!"
                    assert "SBIN" in engine.state_mgr.state["manual_exit_locks"]

    # 5. Lock persistence after process restart
    def test_case_05_manual_exit_lock_persists_across_process_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            df = _make_valid_daily_and_1h_bullish_df(850)
            t0 = df.index[-2]
            t1 = df.index[-1]
            detect_dt = t0.to_pydatetime() + timedelta(minutes=25)
            state_path = Path(tmpdir) / "state.json"

            with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
                eng1 = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                eng1.state_mgr.state["positions"]["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "entry_time": t0.isoformat(),
                    "remaining_qty": 750,
                }
                eng1.state_mgr.state["last_processed_candles"]["SBIN"] = str(t0)
                eng1.state_mgr.save_state()

                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=detect_dt), \
                     patch.object(eng1.session, "post", side_effect=[
                         _make_json_resp({"status": "success", "data": []}),
                         _make_json_resp({"status": "success", "data": {"orders": []}}),
                         _make_json_resp({"status": "success", "data": {"positions": []}}),
                     ]):
                    eng1.reconcile_positionbook()

                # Simulated process restart: fresh engine instance loads same state file
                eval_dt = t1.to_pydatetime() + timedelta(hours=1)
                eng2 = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                assert "SBIN" in eng2.state_mgr.state["manual_exit_locks"]
                eng2.contract_cache["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "exchange": "NFO",
                    "instrument_type": "FUT",
                    "lot_size": 750,
                    "tick_size": 0.05,
                    "expiry": "2026-12-29",
                    "cached_date": eval_dt.strftime("%Y-%m-%d"),
                }

                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                     patch.object(eng2, "fetch_historical_candles", return_value=df), \
                     patch.object(eng2, "submit_and_verify_market_order") as mock_buy:
                    eng2.evaluate_symbol("SBIN")
                    assert not mock_buy.called, "Restarted engine must still enforce manual-exit lock!"

    # 6. Two-phase reset and fresh-signal unlock (+ pending strategy SELL not misclassified)
    def test_case_06_two_phase_reset_and_fresh_signal_unlock(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            df_base = _make_valid_daily_and_1h_bullish_df(850)
            t_exit = df_base.index[-1]
            detect_dt = t_exit.to_pydatetime() + timedelta(minutes=20)
            engine = _new_isolated_engine(tmpdir, cached_date=t_exit.strftime("%Y-%m-%d"))

            # Create manual exit lock
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": (t_exit - timedelta(hours=2)).isoformat(),
                "remaining_qty": 750,
            }
            engine.state_mgr.state["last_processed_candles"]["SBIN"] = str(t_exit)
            engine.state_mgr.save_state()

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=detect_dt), \
                 patch.object(engine.session, "post", side_effect=[
                     _make_json_resp({"status": "success", "data": []}),
                     _make_json_resp({"status": "success", "data": {"orders": []}}),
                     _make_json_resp({"status": "success", "data": {"positions": []}}),
                 ]):
                engine.reconcile_positionbook()

            # Phase 1: Completed 1H candle strictly after manual exit breaks core bullish alignment (tenkan <= kijun / close < cloud_top)
            t_reset = t_exit + timedelta(hours=1)
            df_reset = pd.concat([
                df_base,
                pd.DataFrame(
                    [{"open": 1345.0, "high": 1348.0, "low": 1240.0, "close": 1245.0, "volume": 90000.0}],
                    index=pd.DatetimeIndex([t_reset], name="date"),
                ),
            ])
            eval_reset_dt = t_reset.to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = eval_reset_dt.strftime("%Y-%m-%d")

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_reset_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df_reset), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert not mock_buy.called
                lock = engine.state_mgr.state["manual_exit_locks"]["SBIN"]
                assert lock["reset_observed"] is True
                assert lock["reset_candle_time"] == str(t_reset)

            # Phase 2: Subsequent completed 1H candle produces fresh valid Variant C signal -> unlocks & enters
            # Advance 10 bars so 9-bar Tenkan recovers cleanly above 26-bar Kijun and price closes strongly above Cloud
            t_fresh = t_reset
            recovery_rows = []
            recovery_idx = []
            for k in range(1, 11):
                t_fresh = t_reset + timedelta(hours=k)
                px_r = 1350.0 + k * 4.0
                recovery_idx.append(t_fresh)
                recovery_rows.append({"open": px_r - 2.0, "high": px_r + 7.0, "low": px_r - 3.0, "close": px_r + 6.0, "volume": 95000.0})
            df_fresh = pd.concat([df_reset, pd.DataFrame(recovery_rows, index=pd.DatetimeIndex(recovery_idx, name="date"))])
            eval_fresh_dt = t_fresh.to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = eval_fresh_dt.strftime("%Y-%m-%d")

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_fresh_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df_fresh), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_FRESH", 1392.5, 750, "FILLED")) as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert mock_buy.call_count == 1
                assert "SBIN" not in engine.state_mgr.state["manual_exit_locks"]
                assert "SBIN" in engine.state_mgr.state["positions"]
                assert any(ev.get("status") == "CLEARED" for ev in engine.state_mgr.state["manual_exit_events"])

            # Verify a pending strategy SELL order confirmed FILLED is recorded as STRATEGY_EXIT (no manual lock)
            engine.state_mgr.state["pending_orders"] = {
                "ORD_STRAT_SELL": {
                    "symbol": "SBIN",
                    "contract": "SBIN29DEC26FUT",
                    "action": "SELL",
                    "quantity": 750,
                    "exit_reason": "STOP_LOSS_HIT",
                }
            }
            engine.state_mgr.save_state()

            def _route_strat_sell(url, **kwargs):
                if url.endswith("/positionbook"):
                    return _make_json_resp({"status": "success", "data": []})
                if url.endswith("/orderstatus"):
                    return _make_json_resp({"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 1370.0}})
                if url.endswith("/orderbook"):
                    return _make_json_resp({"status": "success", "data": {"orders": []}})
                return _make_json_resp({"status": "success", "data": {"positions": []}})

            with patch.object(engine.session, "post", side_effect=_route_strat_sell):
                res_sell = engine.reconcile_positionbook()
                assert res_sell["ambiguous"] is False
                assert "SBIN" not in engine.state_mgr.state["positions"]
                assert "SBIN" not in engine.state_mgr.state["manual_exit_locks"]
                assert engine.state_mgr.state["trade_history"][-1]["exit_classification"] == STRATEGY_EXIT_CLASSIFICATION

    # 7. Positionbook API timeout or failure
    def test_case_07_positionbook_api_timeout_persists_ambiguity_and_blocks_entries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
                eng1 = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                with patch.object(eng1.session, "post", side_effect=requests.exceptions.Timeout("Positionbook timed out")):
                    res = eng1.reconcile_positionbook()
                    assert res["status"] == "error"
                    assert res["ambiguous"] is True

                # Persists across restart
                eng2 = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                assert eng2.state_mgr.state["reconciliation_ambiguous"] is True
                assert eng2.state_mgr.state["reconciliation_status"] == "API_FAILURE"

                df = _make_valid_daily_and_1h_bullish_df(850)
                eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
                eng2.contract_cache["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "exchange": "NFO",
                    "instrument_type": "FUT",
                    "lot_size": 750,
                    "tick_size": 0.05,
                    "expiry": "2026-12-29",
                    "cached_date": eval_dt.strftime("%Y-%m-%d"),
                }
                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                     patch.object(eng2, "fetch_historical_candles", return_value=df), \
                     patch.object(eng2, "submit_and_verify_market_order") as mock_buy:
                    eng2.evaluate_symbol("SBIN")
                    assert not mock_buy.called

    # 8. Broker quantity mismatch & same-contract attribution isolation
    def test_case_08_broker_qty_mismatch_and_same_contract_attribution(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
                eng = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                eng.state_mgr.state["positions"]["SBIN"] = {"contract": "SBIN29DEC26FUT", "remaining_qty": 750}
                eng.state_mgr.save_state()

                # Case A: Mismatch without attribution -> QUANTITY_MISMATCH persisted & blocks entries
                with patch.object(eng.session, "post", side_effect=[
                    _make_json_resp({"status": "success", "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": 1500}]}),
                    _make_json_resp({"status": "success", "data": {"orders": []}}),
                    _make_json_resp({"status": "error", "message": "attributed unavailable"}, status_code=404),
                ]):
                    res = eng.reconcile_positionbook()
                    assert res["ambiguous"] is True
                    assert res["reconciliation_status"] == "QUANTITY_MISMATCH"
                eng_reloaded = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")
                assert eng_reloaded.state_mgr.state["reconciliation_ambiguous"] is True

                # Case B: Attributed positions confirms our leg == 750 while external strategy holds +750 on same contract
                with patch.object(eng.session, "post", side_effect=[
                    _make_json_resp({"status": "success", "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": 1500}]}),
                    _make_json_resp({"status": "success", "data": {"orders": []}}),
                    _make_json_resp({
                        "status": "success",
                        "data": {
                            "positions": [{
                                "strategy": "ICHIMOKU_EQUITY_VARIANT_C",
                                "symbol": "SBIN29DEC26FUT",
                                "exchange": "NFO",
                                "product": "NRML",
                                "signed_quantity": 750,
                                "residual_quantity": 750,
                                "reconciliation_status": "RECONCILED",
                            }],
                            "closed_positions": [],
                        },
                    }),
                ]):
                    res_attr = eng.reconcile_positionbook()
                    assert res_attr["ambiguous"] is False
                    assert eng.state_mgr.state["positions"]["SBIN"]["remaining_qty"] == 750

    # 9. Unexpected negative broker quantity
    def test_case_09_unexpected_negative_broker_qty_warns_and_blocks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = _new_isolated_engine(tmpdir)
            engine.state_mgr.state["positions"]["SBIN"] = {"contract": "SBIN29DEC26FUT", "remaining_qty": 750}
            engine.state_mgr.save_state()

            with patch.object(engine.session, "post", side_effect=[
                _make_json_resp({"status": "success", "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": -750}]}),
                _make_json_resp({"status": "success", "data": {"orders": []}}),
                _make_json_resp({"status": "success", "data": {"positions": []}}),
            ]):
                res = engine.reconcile_positionbook()
                assert res["ambiguous"] is True
                assert res["reconciliation_status"] == "ABNORMAL_NEGATIVE_QTY"
                # Must NEVER classify negative qty as flat or delete tracked position
                assert "SBIN" in engine.state_mgr.state["positions"]
                assert "SBIN" not in engine.state_mgr.state["manual_exit_locks"]

    # 10. Missing Daily Cloud and Chikou values fail closed
    def test_case_10_missing_daily_cloud_and_chikou_reject_entry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # 60 bars -> daily_cloud_top is NaN
            df_no_daily = _make_valid_daily_and_1h_bullish_df(60)
            eval_dt = df_no_daily.index[-1].to_pydatetime() + timedelta(hours=1)
            engine = _new_isolated_engine(tmpdir, cached_date=eval_dt.strftime("%Y-%m-%d"))

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df_no_daily), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert not mock_buy.called, "Missing Daily Cloud must fail closed and reject entry!"

            # Full bars but close at t-26 is NaN -> chikou_past_close is NaN
            df_no_chikou = _make_valid_daily_and_1h_bullish_df(850)
            df_no_chikou.iloc[-27, df_no_chikou.columns.get_loc("close")] = np.nan
            eval_dt2 = df_no_chikou.index[-1].to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = eval_dt2.strftime("%Y-%m-%d")

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt2), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df_no_chikou), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert not mock_buy.called, "Missing Chikou past close must fail closed and reject entry!"

    # 11. Invalid contract resolution rejects symbol; open position exit still works
    def test_case_11_invalid_contract_resolution_rejects_entry_but_allows_exit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
                engine = IchimokuEquityEngine(symbols=["SBIN"], host="http://mock:5000", api_key="test_key")

                # Wrong exchange / missing expiry / master mismatch -> returns None
                bad_search = _make_json_resp({
                    "status": "success",
                    "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NSE", "instrumenttype": "CE", "lotsize": 0, "expiry": ""}],
                })
                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=datetime(2026, 11, 20, 10, 0, tzinfo=IST)), \
                     patch.object(engine.session, "post", return_value=bad_search):
                    assert engine.resolve_contract("SBIN") is None

                # Existing open position still triggers SL exit using stored contract even if resolve_contract returns None
                df = _make_valid_daily_and_1h_bullish_df(850)
                eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
                engine.state_mgr.state["positions"]["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "entry_time": "2026-11-20T10:15:00+05:30",
                    "entry_price": 2000.0,
                    "stop_price": 1900.0,
                    "target_price": 2200.0,
                    "initial_qty": 750,
                    "remaining_qty": 750,
                }
                engine.state_mgr.save_state()

                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                     patch.object(engine, "resolve_contract", return_value=None), \
                     patch.object(engine, "fetch_historical_candles", return_value=df), \
                     patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_SL", 1350.0, 750, "FILLED")) as mock_sell:
                    engine.evaluate_symbol("SBIN")
                    assert mock_sell.call_count == 1
                    assert "SBIN" not in engine.state_mgr.state["positions"]

    # 12. Partial fills, unresolved orders, and duplicate-entry protection
    def test_case_12_partial_exit_unresolved_orders_and_no_duplicate_entry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
            engine = _new_isolated_engine(tmpdir, cached_date=eval_dt.strftime("%Y-%m-%d"))

            # A. Partial SELL exit (750 of 1500) must retain remaining 750 in positions
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": 2000.0,
                "stop_price": 1900.0,
                "target_price": 2200.0,
                "initial_qty": 1500,
                "remaining_qty": 1500,
            }
            engine.state_mgr.save_state()

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_P_SELL", 1350.0, 750, "PARTIALLY_FILLED_REMAINDER_CANCELLED")):
                engine.evaluate_symbol("SBIN")
                assert "SBIN" in engine.state_mgr.state["positions"]
                assert engine.state_mgr.state["positions"]["SBIN"]["remaining_qty"] == 750

            # B. Pending BUY order later confirmed FILLED during reconciliation creates tracked position
            engine.state_mgr.state["positions"] = {}
            engine.state_mgr.state["pending_orders"] = {
                "ORD_PEND_BUY": {
                    "symbol": "SBIN",
                    "contract": "SBIN29DEC26FUT",
                    "action": "BUY",
                    "quantity": 750,
                    "atr": 12.0,
                    "tick_size": 0.05,
                    "sector": "BANKING",
                    "timestamp": "2026-11-20T10:15:00+05:30",
                }
            }
            engine.state_mgr.save_state()

            def _route_pending_buy(url, **kwargs):
                if url.endswith("/positionbook"):
                    return _make_json_resp({"status": "success", "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": 750}]})
                if url.endswith("/orderstatus"):
                    return _make_json_resp({"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 820.0}})
                if url.endswith("/orderbook"):
                    return _make_json_resp({"status": "success", "data": {"orders": []}})
                return _make_json_resp({"status": "success", "data": {"positions": []}})

            with patch.object(engine.session, "post", side_effect=_route_pending_buy):
                res = engine.reconcile_positionbook()
                assert res["ambiguous"] is False
                assert "ORD_PEND_BUY" not in engine.state_mgr.state["pending_orders"]
                assert "SBIN" in engine.state_mgr.state["positions"]
                assert engine.state_mgr.state["positions"]["SBIN"]["entry_price"] == 820.0

            # C. No duplicate entry on same completed candle
            engine.state_mgr.state["positions"] = {}
            engine.state_mgr.state["last_processed_candles"] = {}
            engine.state_mgr.state["daily_pnl"] = 0.0
            engine.state_mgr.state["trade_history"] = []
            engine.state_mgr.save_state()
            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_ONCE", 1350.0, 750, "FILLED")) as mock_buy:
                engine.evaluate_symbol("SBIN")
                engine.evaluate_symbol("SBIN")
                assert mock_buy.call_count == 1

    # Additional regression guards: cache hit completed-candle filter, corrupt state fail-closed, external contract block
    def test_case_13_cache_hit_filters_forming_candle_and_corrupt_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            state_path.write_text("{corrupt json", encoding="utf-8")
            mgr = PersistentStateManager(state_path)
            assert mgr.state["reconciliation_ambiguous"] is True
            assert mgr.state["reconciliation_status"] == "STATE_CORRUPT"
            assert any(p.name.startswith("state.corrupt_") for p in Path(tmpdir).iterdir())

            # Cache hit (<120s) must still strip forming candle
            engine = _new_isolated_engine(tmpdir, cached_date="2026-11-26")
            now_ist = datetime(2026, 11, 26, 10, 30, tzinfo=IST)
            bars = _make_valid_daily_and_1h_bullish_df(60)
            bars.index = pd.DatetimeIndex(
                [datetime(2026, 11, 26, 9, 15, tzinfo=IST) - timedelta(hours=(59 - i)) for i in range(59)]
                + [datetime(2026, 11, 26, 10, 15, tzinfo=IST)],
                name="date",
            )
            engine.candle_cache["SBIN"] = bars
            engine.last_candle_fetch_time["SBIN"] = 10**12  # future-safe recent fetch simulation
            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=now_ist), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.time.time", return_value=10**12 + 10):
                trimmed = engine.fetch_historical_candles("SBIN", limit=100)
                assert trimmed is not None
                assert trimmed.index[-1] < datetime(2026, 11, 26, 10, 15, tzinfo=IST)

            # External same-contract position blocks fresh colliding entry when locally flat
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = eval_dt.strftime("%Y-%m-%d")
            engine.state_mgr.state["positions"] = {}
            engine.state_mgr.state["reconciliation_ambiguous"] = False
            engine.state_mgr.state["reconciliation_status"] = "OK"
            engine.state_mgr.state["external_contract_positions"] = {"SBIN29DEC26FUT": 750}
            engine.state_mgr.save_state()

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert not mock_buy.called

    def test_case_14_unresolved_pending_sell_with_flat_positionbook_defers_manual_exit_and_survives_restart(self):
        """
        Reproduces exact failure sequence:
          - Unresolved SELL in pending_orders
          - Positionbook reports flat (0 qty)
          - /api/v1/orderstatus fails AND /api/v1/orderbook fails
        Verifies:
          - NOT classified as MANUAL_OR_EXTERNAL_EXIT
          - Tracked position and pending SELL preserved
          - PENDING_ORDER_UNRESOLVED persisted across restart
          - New entries and duplicate SELLs blocked
          - Subsequent scan resolves cleanly to STRATEGY_EXIT when FILLED (or MANUAL_OR_EXTERNAL_EXIT if CANCELLED)
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)

            with patch("strategies.liveonopenalgo.ichimoku_equity.STATE_FILE_PATH", state_path):
                eng1 = IchimokuEquityEngine(symbols=["SBIN", "NTPC"], host="http://mock:5000", api_key="test_key")
                eng1.state_mgr.state["positions"]["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "entry_time": "2026-11-20T10:15:00+05:30",
                    "entry_price": 2000.0,
                    "stop_price": 1900.0,
                    "target_price": 2200.0,
                    "initial_qty": 750,
                    "remaining_qty": 750,
                }
                eng1.state_mgr.state["pending_orders"]["ORD_PEND_SELL_1"] = {
                    "symbol": "SBIN",
                    "contract": "SBIN29DEC26FUT",
                    "action": "SELL",
                    "quantity": 750,
                    "exit_reason": "STOP_LOSS_HIT",
                    "timestamp": "2026-11-20T11:15:00+05:30",
                }
                eng1.state_mgr.save_state()

                def _route_outage(url, **kwargs):
                    if url.endswith("/positionbook"):
                        return _make_json_resp({"status": "success", "data": []})
                    if url.endswith("/orderstatus") or url.endswith("/orderbook"):
                        raise requests.exceptions.Timeout("Endpoint unreachable")
                    return _make_json_resp({"status": "success", "data": {"positions": []}})

                with patch.object(eng1.session, "post", side_effect=_route_outage):
                    res = eng1.reconcile_positionbook()
                    assert res["ambiguous"] is True
                    assert res["reconciliation_status"] == "PENDING_ORDER_UNRESOLVED"
                    assert "SBIN" in eng1.state_mgr.state["positions"]
                    assert eng1.state_mgr.state["positions"]["SBIN"]["remaining_qty"] == 750
                    assert "ORD_PEND_SELL_1" in eng1.state_mgr.state["pending_orders"]
                    assert "SBIN" not in eng1.state_mgr.state["manual_exit_locks"]
                    assert len(eng1.state_mgr.state["manual_exit_events"]) == 0

                # Simulate process restart: state must preserve position, pending SELL, and PENDING_ORDER_UNRESOLVED
                eng2 = IchimokuEquityEngine(symbols=["SBIN", "NTPC"], host="http://mock:5000", api_key="test_key")
                assert eng2.state_mgr.state["reconciliation_ambiguous"] is True
                assert eng2.state_mgr.state["reconciliation_status"] == "PENDING_ORDER_UNRESOLVED"
                assert "SBIN" in eng2.state_mgr.state["positions"]
                assert "ORD_PEND_SELL_1" in eng2.state_mgr.state["pending_orders"]
                assert "SBIN" not in eng2.state_mgr.state["manual_exit_locks"]

                # Evaluate SBIN (SL breached) and NTPC (fresh entry candidate): neither duplicate SELL nor new BUY permitted
                eng2.contract_cache["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "exchange": "NFO",
                    "instrument_type": "FUT",
                    "lot_size": 750,
                    "tick_size": 0.05,
                    "expiry": "2026-12-29",
                    "cached_date": eval_dt.strftime("%Y-%m-%d"),
                }
                eng2.contract_cache["NTPC"] = {
                    "contract": "NTPC29DEC26FUT",
                    "exchange": "NFO",
                    "instrument_type": "FUT",
                    "lot_size": 1500,
                    "tick_size": 0.05,
                    "expiry": "2026-12-29",
                    "cached_date": eval_dt.strftime("%Y-%m-%d"),
                }
                with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                     patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                     patch.object(eng2, "fetch_historical_candles", return_value=df), \
                     patch.object(eng2, "submit_and_verify_market_order") as mock_ord:
                    eng2.evaluate_symbol("SBIN")
                    eng2.evaluate_symbol("NTPC")
                    assert not mock_ord.called

                # Subsequent scan: /api/v1/orderstatus recovers and confirms FILLED -> STRATEGY_EXIT, no manual lock
                def _route_recovered_filled(url, **kwargs):
                    if url.endswith("/positionbook"):
                        return _make_json_resp({"status": "success", "data": []})
                    if url.endswith("/orderstatus"):
                        return _make_json_resp({"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 1890.0}})
                    if url.endswith("/orderbook"):
                        return _make_json_resp({"status": "success", "data": {"orders": []}})
                    return _make_json_resp({"status": "success", "data": {"positions": []}})

                with patch.object(eng2.session, "post", side_effect=_route_recovered_filled):
                    res_ok = eng2.reconcile_positionbook()
                    assert res_ok["ambiguous"] is False
                    assert res_ok["reconciliation_status"] == "OK"
                    assert "SBIN" not in eng2.state_mgr.state["positions"]
                    assert "ORD_PEND_SELL_1" not in eng2.state_mgr.state["pending_orders"]
                    assert "SBIN" not in eng2.state_mgr.state["manual_exit_locks"]
                    assert eng2.state_mgr.state["trade_history"][-1]["exit_classification"] == STRATEGY_EXIT_CLASSIFICATION

                # Contrast: if pending SELL recovers as CANCELLED (0 filled) while broker flat -> NOW classify MANUAL_OR_EXTERNAL_EXIT
                eng2.state_mgr.state["positions"]["SBIN"] = {
                    "contract": "SBIN29DEC26FUT",
                    "entry_time": "2026-11-20T12:15:00+05:30",
                    "remaining_qty": 750,
                }
                eng2.state_mgr.state["pending_orders"]["ORD_PEND_SELL_CAN"] = {
                    "symbol": "SBIN",
                    "contract": "SBIN29DEC26FUT",
                    "action": "SELL",
                    "quantity": 750,
                }
                eng2.state_mgr.save_state()

                def _route_recovered_cancelled(url, **kwargs):
                    if url.endswith("/positionbook"):
                        return _make_json_resp({"status": "success", "data": []})
                    if url.endswith("/orderstatus"):
                        return _make_json_resp({"status": "success", "data": {"order_status": "CANCELLED", "filled_quantity": 0}})
                    if url.endswith("/orderbook"):
                        return _make_json_resp({"status": "success", "data": {"orders": []}})
                    return _make_json_resp({"status": "success", "data": {"positions": []}})

                with patch.object(eng2.session, "post", side_effect=_route_recovered_cancelled):
                    res_can = eng2.reconcile_positionbook()
                    assert res_can["ambiguous"] is False
                    assert "ORD_PEND_SELL_CAN" not in eng2.state_mgr.state["pending_orders"]
                    assert "SBIN" not in eng2.state_mgr.state["positions"]
                    assert eng2.state_mgr.state["manual_exit_locks"]["SBIN"]["exit_classification"] == MANUAL_EXIT_CLASSIFICATION

    def test_case_15_partial_sell_reconciliation_and_bounded_prompt_retry(self):
        """
        Verifies:
          A. Partial SELL remainder (750 of 1500) is reconciled and retried once cleanly inside scan_universe().
          B. If retry is still partial (350 of 750), remaining_qty=400 is preserved and NO uncontrolled 3rd retry fires.
          C. If post-partial reconciliation is ambiguous, prompt retry is skipped safely.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
            engine = _new_isolated_engine(tmpdir, cached_date=eval_dt.strftime("%Y-%m-%d"))

            # A. Initial partial SELL (750/1500) followed by 1 bounded reconciled retry (750/750)
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": 2000.0,
                "stop_price": 1900.0,
                "target_price": 2200.0,
                "initial_qty": 1500,
                "remaining_qty": 1500,
            }
            engine.state_mgr.save_state()

            broker_qty_box = {"qty": 1500}

            def _route_pb(url, **kwargs):
                if url.endswith("/analyzer"):
                    return _make_json_resp({"status": "success", "data": {"mode": "analyze", "analyze_mode": True}})
                if url.endswith("/positionbook"):
                    return _make_json_resp({"status": "success", "data": [{"symbol": "SBIN29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": broker_qty_box["qty"]}]})
                if url.endswith("/orderbook"):
                    return _make_json_resp({"status": "success", "data": {"orders": []}})
                return _make_json_resp({"status": "success", "data": {"positions": []}})

            def _mock_sell_side_effect(action, contract, qty, **kwargs):
                if qty == 1500:
                    broker_qty_box["qty"] = 750
                    return (True, "ORD_P1", 1350.0, 750, "PARTIALLY_FILLED_REMAINDER_CANCELLED")
                broker_qty_box["qty"] = 0
                return (True, "ORD_P2", 1352.0, 750, "FILLED")

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch.object(engine, "write_heartbeat"), \
                 patch.object(engine.session, "post", side_effect=_route_pb), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order", side_effect=_mock_sell_side_effect) as mock_sell:
                engine.scan_universe()
                assert mock_sell.call_count == 2
                assert mock_sell.call_args_list[0][0] == ("SELL", "SBIN29DEC26FUT", 1500)
                assert mock_sell.call_args_list[1][0] == ("SELL", "SBIN29DEC26FUT", 750)
                assert "SBIN" not in engine.state_mgr.state["positions"]
                assert len(engine.state_mgr.state["trade_history"]) == 2

            # B. Retry also partially fills (350 of 750) -> cap prevents uncontrolled 3rd submission
            engine.state_mgr.state["positions"]["SBIN"] = {
                "contract": "SBIN29DEC26FUT",
                "entry_time": "2026-11-20T10:15:00+05:30",
                "entry_price": 2000.0,
                "stop_price": 1900.0,
                "target_price": 2200.0,
                "initial_qty": 750,
                "remaining_qty": 750,
                "partial_exit_pending_retry": True,
                "partial_exit_retries": 0,
                "partial_exit_candle": str(df.index[-1]),
                "partial_exit_reason": "STOP_LOSS_HIT",
            }
            engine.state_mgr.save_state()
            broker_qty_box["qty"] = 750

            with patch.object(engine.session, "post", side_effect=_route_pb), \
                 patch.object(engine, "submit_and_verify_market_order", return_value=(True, "ORD_P3", 1350.0, 350, "PARTIALLY_FILLED_REMAINDER_CANCELLED")) as mock_retry:
                engine._retry_pending_partial_exits()
                assert mock_retry.call_count == 1
                assert engine.state_mgr.state["positions"]["SBIN"]["remaining_qty"] == 400
                assert engine.state_mgr.state["positions"]["SBIN"]["partial_exit_retries"] == 1
                assert engine.state_mgr.state["positions"]["SBIN"]["partial_exit_pending_retry"] is False
                # Calling again must NOT submit an uncontrolled extra order
                engine._retry_pending_partial_exits()
                assert mock_retry.call_count == 1

            # C. Ambiguous reconciliation skips prompt retry safely
            engine.state_mgr.state["positions"]["SBIN"]["partial_exit_pending_retry"] = True
            engine.state_mgr.state["positions"]["SBIN"]["partial_exit_retries"] = 0
            broker_qty_box["qty"] = 999  # Mismatch vs local 400
            with patch.object(engine.session, "post", side_effect=_route_pb), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_blocked:
                engine._retry_pending_partial_exits()
                assert not mock_blocked.called
                assert engine.state_mgr.state["reconciliation_status"] == "QUANTITY_MISMATCH"


# ==============================================================================
# GATE 13: CLIENT-SIDE FAIL-CLOSED PAPER-MODE GUARD
# ==============================================================================
class TestPaperModeFailClosedGuard:
    """Verifies server-controlled default routing and opt-in PAPER_MODE_REQUIRED=true fail-closed guard."""

    def test_default_server_mode_follows_vikashiname_live_and_analyze(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PAPER_MODE_REQUIRED", None)
            engine = _new_isolated_engine(tmpdir)
            assert engine._is_paper_mode_required() is False

            called_urls = []

            def _route(url, **kwargs):
                called_urls.append(url)
                if url.endswith("/analyzer"):
                    return _make_json_resp({"status": "success", "data": {"mode": "live", "analyze_mode": False}})
                if url.endswith("/placeorder"):
                    return _make_json_resp({"status": "success", "orderid": "ORD_LIVE_OK"})
                return _make_json_resp(
                    {"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 805.0}}
                )

            with patch.object(engine.session, "post", side_effect=_route):
                ok, oid, avg_px, qty, msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                assert ok is True
                assert oid == "ORD_LIVE_OK"
                assert avg_px == 805.0
                assert qty == 750
                assert msg == "FILLED"
                assert any(u.endswith("/api/v1/placeorder") for u in called_urls)

    def test_verify_paper_mode_allows_confirmed_analyze_mode(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"PAPER_MODE_REQUIRED": "true"}):
            engine = _new_isolated_engine(tmpdir)
            analyzer_ok = _make_json_resp(
                {"status": "success", "data": {"mode": "analyze", "analyze_mode": True, "total_logs": 0}}
            )
            place_ok = _make_json_resp({"status": "success", "orderid": "ORD_ANALYZE_1"})
            status_ok = _make_json_resp(
                {"status": "success", "data": {"order_status": "FILLED", "filled_quantity": 750, "average_price": 805.0}}
            )
            called_urls = []

            def _route(url, **kwargs):
                called_urls.append(url)
                if url.endswith("/analyzer"):
                    return analyzer_ok
                if url.endswith("/placeorder"):
                    return place_ok
                return status_ok

            with patch.object(engine.session, "post", side_effect=_route):
                mode_ok, mode_str = engine.verify_paper_mode()
                assert mode_ok is True
                assert mode_str == "analyze"

                ok, oid, avg_px, qty, msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                assert ok is True
                assert oid == "ORD_ANALYZE_1"
                assert avg_px == 805.0
                assert qty == 750
                assert msg == "FILLED"
                assert any(u.endswith("/api/v1/placeorder") for u in called_urls)

    def test_verify_paper_mode_blocks_live_mode_across_all_order_and_scan_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"PAPER_MODE_REQUIRED": "true"}):
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
            engine = _new_isolated_engine(tmpdir, cached_date=eval_dt.strftime("%Y-%m-%d"))

            called_urls = []

            def _live_route(url, **kwargs):
                called_urls.append(url)
                if url.endswith("/ping"):
                    return _make_json_resp({"status": "success"})
                if url.endswith("/analyzer"):
                    return _make_json_resp({"status": "success", "data": {"mode": "live", "analyze_mode": False}})
                raise AssertionError(f"Unexpected downstream call while LIVE mode is blocked: {url}")

            with patch.object(engine.session, "post", side_effect=_live_route):
                mode_ok, mode_str = engine.verify_paper_mode()
                assert mode_ok is False
                assert mode_str == "live"

                # Direct order submission blocked (BUY, SELL) without hitting /api/v1/placeorder
                ok_buy, oid_b, _, q_b, msg_b = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                assert ok_buy is False
                assert oid_b is None
                assert q_b == 0
                assert msg_b == "PAPER_MODE_GUARD_BLOCKED:live"

                ok_sell, oid_s, _, q_s, msg_s = engine.submit_and_verify_market_order("SELL", "SBIN29DEC26FUT", 750)
                assert ok_sell is False
                assert oid_s is None
                assert q_s == 0
                assert msg_s == "PAPER_MODE_GUARD_BLOCKED:live"

                # scan_universe and run startup also block immediately
                with patch.object(engine, "write_heartbeat"):
                    engine.scan_universe()
                with patch.object(engine, "pre_resolve_contracts") as mock_pre:
                    engine.run()
                    assert not mock_pre.called

                assert not any(u.endswith("/placeorder") for u in called_urls)

    def test_verify_paper_mode_blocks_api_unavailable_without_stale_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"PAPER_MODE_REQUIRED": "true"}):
            engine = _new_isolated_engine(tmpdir)
            called_urls = []

            # First call succeeds in analyze mode
            with patch.object(
                engine.session,
                "post",
                return_value=_make_json_resp({"status": "success", "data": {"mode": "analyze", "analyze_mode": True}}),
            ):
                assert engine.verify_paper_mode() == (True, "analyze")

            # Immediately afterwards API times out / returns HTTP 500 -> must STILL fail closed (no cache bypass)
            def _down_route(url, **kwargs):
                called_urls.append(url)
                raise requests.exceptions.Timeout("Analyzer endpoint timed out")

            with patch.object(engine.session, "post", side_effect=_down_route):
                ok, oid, _, qty, msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                assert ok is False
                assert oid is None
                assert qty == 0
                assert msg.startswith("PAPER_MODE_GUARD_BLOCKED:ANALYZER_UNAVAILABLE:")
                assert called_urls == [f"{engine.host}/api/v1/analyzer"]

            called_urls.clear()
            with patch.object(engine.session, "post", return_value=_make_json_resp({"status": "error"}, status_code=500)):
                ok2, _, _, _, msg2 = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                assert ok2 is False
                assert msg2 == "PAPER_MODE_GUARD_BLOCKED:ANALYZER_HTTP_500"

    def test_verify_paper_mode_blocks_malformed_or_unidentified_responses(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {"PAPER_MODE_REQUIRED": "true"}):
            engine = _new_isolated_engine(tmpdir)

            bad_json_resp = MagicMock(status_code=200)
            bad_json_resp.json.side_effect = ValueError("Invalid JSON")

            malformed_cases = [
                bad_json_resp,
                _make_json_resp({"status": "error", "data": {"mode": "analyze", "analyze_mode": True}}),
                _make_json_resp({"status": "success", "data": None}),
                _make_json_resp({"status": "success", "data": {"mode": "analyze", "analyze_mode": "true"}}),
                _make_json_resp({"status": "success", "data": {"mode": "analyze"}}),
                _make_json_resp({"status": "success", "data": {"analyze_mode": True}}),
                _make_json_resp({"status": "success", "data": {"mode": "live", "analyze_mode": True}}),
            ]

            for resp in malformed_cases:
                called_urls = []

                def _mock_post(url, _r=resp, **kwargs):
                    called_urls.append(url)
                    return _r

                with patch.object(engine.session, "post", side_effect=_mock_post):
                    ok, oid, _, qty, msg = engine.submit_and_verify_market_order("BUY", "SBIN29DEC26FUT", 750)
                    assert ok is False
                    assert oid is None
                    assert qty == 0
                    assert msg.startswith("PAPER_MODE_GUARD_BLOCKED:")
                    assert not any(u.endswith("/placeorder") for u in called_urls)


# ==============================================================================
# GATE 14: LOG REVIEW REMEDIATIONS (ATTRIBUTION, EARLY SKIP, BOUNDARY DRIFT)
# ==============================================================================
class TestLogReviewRemediations:
    """Verifies fixes derived from live 2026-12-22 Linux execution log."""

    def test_untracked_own_strategy_position_blocks_entries_when_local_state_flat(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = _new_isolated_engine(tmpdir, symbols=["MARUTI", "SBIN"])
            engine.state_mgr.state["positions"] = {}
            engine.state_mgr.save_state()

            pb_resp = _make_json_resp({
                "status": "success",
                "data": [{"symbol": "MARUTI29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": 50}],
            })
            attr_resp = _make_json_resp({
                "status": "success",
                "data": {
                    "positions": [{
                        "strategy": ichimoku_mod.STRATEGY_NAME,
                        "symbol": "MARUTI29DEC26FUT",
                        "exchange": "NFO",
                        "product": "NRML",
                        "signed_quantity": 50,
                        "reconciliation_status": "RECONCILED",
                    }],
                    "closed_positions": [],
                },
            })

            with patch.object(engine.session, "post", side_effect=[pb_resp, attr_resp]), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.send_telegram_alert") as mock_alert:
                res = engine.reconcile_positionbook()
                assert res["ambiguous"] is True
                assert res["reconciliation_status"] == "UNTRACKED_STRATEGY_POSITION"
                assert "MARUTI" not in engine.state_mgr.state["positions"]
                assert engine.state_mgr.state["external_contract_positions"]["MARUTI29DEC26FUT"] == 50
                assert mock_alert.called

            # Fresh entry on another symbol (SBIN) must also be blocked while own strategy position is untracked
            df = _make_valid_daily_and_1h_bullish_df(850)
            eval_dt = df.index[-1].to_pydatetime() + timedelta(hours=1)
            engine.contract_cache["SBIN"]["cached_date"] = eval_dt.strftime("%Y-%m-%d")
            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=eval_dt), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_entry_allowed_time", return_value=True), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.is_within_expiry_blackout", return_value=(False, "NORMAL")), \
                 patch.object(engine, "fetch_historical_candles", return_value=df), \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("SBIN")
                assert not mock_buy.called

    def test_truly_external_same_contract_skips_history_fetch_and_keeps_others_active(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = _new_isolated_engine(tmpdir, symbols=["MARUTI", "SBIN"])
            engine.contract_cache["MARUTI"] = {
                "contract": "MARUTI29DEC26FUT",
                "exchange": "NFO",
                "instrument_type": "FUT",
                "lot_size": 50,
                "tick_size": 0.05,
                "expiry": "2026-12-29",
                "cached_date": "2026-12-22",
            }
            engine.state_mgr.state["positions"] = {}
            engine.state_mgr.save_state()

            pb_resp = _make_json_resp({
                "status": "success",
                "data": [{"symbol": "MARUTI29DEC26FUT", "exchange": "NFO", "product": "NRML", "quantity": 50}],
            })
            attr_resp = _make_json_resp({"status": "success", "data": {"positions": [], "closed_positions": []}})

            with patch.object(engine.session, "post", side_effect=[pb_resp, attr_resp]):
                res = engine.reconcile_positionbook()
                assert res["ambiguous"] is False
                assert res["reconciliation_status"] == "OK"
                assert engine.state_mgr.state["external_contract_positions"]["MARUTI29DEC26FUT"] == 50

            with patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", return_value=datetime(2026, 12, 22, 12, 15, 5, tzinfo=IST)), \
                 patch.object(engine, "fetch_historical_candles") as mock_fetch, \
                 patch.object(engine, "submit_and_verify_market_order") as mock_buy:
                engine.evaluate_symbol("MARUTI")
                assert not mock_fetch.called, "Conflicted symbol should skip before fetching candles"
                assert not mock_buy.called

    def test_run_uses_post_scan_clock_and_avoids_duplicate_startup_reconcile(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = _new_isolated_engine(tmpdir, symbols=["SBIN"])
            pre_scan_now = datetime(2026, 12, 22, 11, 38, 11, tzinfo=IST)
            post_scan_now = datetime(2026, 12, 22, 11, 38, 33, tzinfo=IST)
            captured_boundary_args = []
            captured_skip_flags = []

            def _fake_scan(skip_reconcile=False):
                captured_skip_flags.append(skip_reconcile)
                engine.is_running = False  # Run exactly one loop iteration

            def _fake_boundary(now_dt=None, buffer_seconds=2):
                captured_boundary_args.append((now_dt, buffer_seconds))
                return 0.0

            with patch.object(engine, "check_openalgo_connection", return_value=True), \
                 patch.object(engine, "verify_paper_mode", return_value=(False, "live")), \
                 patch.object(engine, "pre_resolve_contracts"), \
                 patch.object(engine, "reconcile_positionbook") as mock_rec, \
                 patch.object(engine, "scan_universe", side_effect=_fake_scan), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.get_current_ist", side_effect=[pre_scan_now, post_scan_now]), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.get_seconds_to_next_candle_boundary", side_effect=_fake_boundary), \
                 patch("strategies.liveonopenalgo.ichimoku_equity.time.sleep"):
                engine.run()

            assert mock_rec.call_count == 1
            assert captured_skip_flags == [True]
            assert captured_boundary_args == [(post_scan_now, 3)]





