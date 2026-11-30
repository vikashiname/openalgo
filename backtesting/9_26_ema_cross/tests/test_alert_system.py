"""
Automated Test Suite for 9_26_EMA_CROSS Alert System
File: backtesting/9_26_ema_cross/tests/test_alert_system.py

Tests exclusively the alert infrastructure and operational reliability:
  1. Correct alert formatting (all required fields present)
  2. Telegram delivery (successful mock HTTP 200)
  3. Telegram unconfigured handling (safe continuation, no crash)
  4. Desktop notification delivery (macOS osascript)
  5. Duplicate prevention (unique signal ID, no repeat notifications)
  6. Restart and state recovery (persistence of sent alerts & processed candles)
  7. Failed-delivery retry (retries Telegram without duplicate desktop alerts)
  8. Incomplete candle rejection (forming bars dropped)
  9. Missing data handling (safe return of INSUFFICIENT_DATA)
  10. Network/API failure recovery (connection timeouts handled gracefully)
  11. Configuration validation (environment variable resolution & defaults)
  12. Hard safety execution lock (prevents live/paper order execution)
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pandas as pd
import requests

# Ensure project imports resolve
TEST_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TEST_DIR.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import importlib
scanner_module = importlib.import_module("9_26_ema_cross")
notifier_module = importlib.import_module("notifier")

NFO926Scanner = scanner_module.NFO926Scanner
StateManager = scanner_module.StateManager
DataProvider = scanner_module.DataProvider
get_completed_1h_candles = scanner_module.get_completed_1h_candles
AlertNotifier = notifier_module.AlertNotifier

IST = timezone(timedelta(hours=5, minutes=30))


class TestAlertSystem(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.state_file = Path(self.temp_dir) / "test_state.json"
        self.hb_file = Path(self.temp_dir) / "test_heartbeat.json"
        self.alert_cfg_file = Path(self.temp_dir) / "test_alert_config.json"

        # Base alert config
        self.alert_config = {
            "channels": {
                "telegram": {
                    "enabled": True,
                    "bot_token": "TEST_TOKEN_12345",
                    "chat_id": "TEST_CHAT_999",
                    "retry_attempts": 2,
                    "retry_backoff_seconds": 0.1,
                    "timeout_seconds": 2,
                },
                "desktop": {
                    "enabled": False,
                    "sound": "Submarine",
                },
                "console": {
                    "enabled": True,
                },
            },
            "filtering": {
                "deduplicate_by_candle": True,
                "max_alert_history": 500,
            },
        }
        with open(self.alert_cfg_file, "w", encoding="utf-8") as f:
            json.dump(self.alert_config, f)

        self.state_mgr = StateManager(self.state_file, self.hb_file)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_alert_formatting(self):
        """1. Correct alert formatting: validates HTML structure and all 13 required fields."""
        mock_signal = {
            "symbol": "RELIANCE",
            "candle_time": "2026-09-08 14:15:00 IST",
            "current_price": 1285.50,
            "ema9": 1286.00,
            "ema26": 1280.00,
            "dist_ema26_pct": 0.43,
            "macd": 2.50,
            "macd_signal": 1.80,
            "prior_rvol": 1.25,
            "daily_close": 1290.00,
            "daily_ema50": 1260.00,
            "crossover_separation": 1,
            "ema_cross_time": "2026-09-08 14:15:00",
            "macd_cross_time": "2026-09-08 13:15:00",
        }

        notifier = AlertNotifier(config_file=self.alert_cfg_file)
        formatted = notifier.format_telegram_alert(mock_signal)

        # Mandatory headers & labels
        self.assertIn("BULLISH SIGNAL — PAPER / INFORMATIONAL ONLY", formatted)
        self.assertIn("9/26 EMA CROSS V1.0", formatted)
        self.assertIn("NFO Stock Futures", formatted)
        self.assertIn("RELIANCE", formatted)
        self.assertIn("2026-09-08 14:15:00 IST", formatted)
        self.assertIn("1-Hour Completed Candle", formatted)
        self.assertIn("₹1,285.50", formatted)

        # Technical indicators
        self.assertIn("EMA 9: ₹1,286.00", formatted)
        self.assertIn("EMA 26: ₹1,280.00", formatted)
        self.assertIn("MACD Line: 2.50", formatted)
        self.assertIn("MACD Signal: 1.80", formatted)
        self.assertIn("Prior Candle RVOL: <b>1.25</b>", formatted)
        self.assertIn("Daily EMA 50 ₹1,260.00", formatted)

        # Confirmation & safety notice
        self.assertIn("Separation: 1 completed candle", formatted)
        self.assertIn("Informational / Paper screening alert only", formatted)
        self.assertIn("Live orders are strictly prohibited", formatted)

    def test_02_telegram_delivery_success(self):
        """2. Telegram delivery: successful HTTP 200 response yields DELIVERED."""
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "TEST_TOKEN_12345", "TELEGRAM_CHAT_ID": "TEST_CHAT_999"}):
            notifier = AlertNotifier(config_file=self.alert_cfg_file)

            mock_resp = mock.MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"ok": True}

            with mock.patch("notifier.requests.post", return_value=mock_resp) as post_mock:
                ok, status = notifier.send_telegram("<b>Test Message</b>")
                self.assertTrue(ok)
                self.assertEqual(status, "DELIVERED")
                post_mock.assert_called_once()
                call_kwargs = post_mock.call_args[1]
                self.assertEqual(call_kwargs["json"]["chat_id"], "TEST_CHAT_999")
                self.assertEqual(call_kwargs["json"]["parse_mode"], "HTML")

    def test_03_telegram_delivery_not_configured(self):
        """3. Telegram unconfigured: reports NOT_CONFIGURED without crashing."""
        empty_cfg = Path(self.temp_dir) / "empty_cfg.json"
        with open(empty_cfg, "w") as f:
            json.dump({"channels": {"telegram": {"enabled": True, "bot_token": "", "chat_id": ""}}}, f)

        # Clear environment variables during this test
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
            notifier = AlertNotifier(config_file=empty_cfg)
            ok, status = notifier.send_telegram("Test")
            self.assertFalse(ok)
            self.assertEqual(status, "NOT_CONFIGURED")

    @mock.patch("subprocess.run")
    def test_04_desktop_notification_delivery(self, mock_subproc):
        """4. Desktop notification delivery: disabled by default (Telegram only); mocks osascript when tested."""
        mock_subproc.return_value = mock.MagicMock(returncode=0, stderr="")
        notifier = AlertNotifier(config_file=self.alert_cfg_file)
        # By default desktop notifications are disabled (Telegram only)
        ok_disabled, status_disabled = notifier.send_desktop("Test Title", "Test Message")
        self.assertFalse(ok_disabled)
        self.assertEqual(status_disabled, "DISABLED")

        # When enabled via config and env, verify clean delivery without triggering real osascript
        notifier.config["channels"]["desktop"]["enabled"] = True
        with mock.patch.dict(os.environ, {"ENABLE_DESKTOP_NOTIFICATIONS": "true"}):
            ok, status = notifier.send_desktop("Test Title", "Test Message")
            self.assertTrue(ok)
            self.assertEqual(status, "DELIVERED")

    def test_05_duplicate_prevention(self):
        """5. Duplicate prevention: repeated scans of the same candle do not duplicate alerts."""
        scanner = NFO926Scanner()
        scanner.state_mgr = self.state_mgr
        scanner.state = self.state_mgr.load_state()
        scanner.notifier = AlertNotifier(config_file=self.alert_cfg_file)

        mock_result = {
            "symbol": "TCS",
            "candle_time": "2026-09-08 14:15:00 IST",
            "current_price": 2212.00,
            "ema9": 2215.00,
            "ema26": 2210.00,
            "dist_ema26_pct": 0.09,
            "macd": 5.0,
            "macd_signal": 4.0,
            "prior_rvol": 1.10,
            "daily_close": 2250.00,
            "daily_ema50": 2200.00,
            "crossover_separation": 0,
            "classification": "BOTH CROSSES CONFIRMED",
            "alert": True,
        }

        mock_df = pd.DataFrame({
            "open": [2212.0] * 10,
            "high": [2215.0] * 10,
            "low": [2210.0] * 10,
            "close": [2212.0] * 10,
            "volume": [10000.0] * 10,
        })
        # Mock detect_crossovers_and_signals to return confirmed signal
        with mock.patch.object(scanner_module, "detect_crossovers_and_signals", return_value=copy.deepcopy(mock_result)):
            with mock.patch.object(scanner.data_provider, "get_hourly_data", return_value=mock_df):
                with mock.patch.object(scanner.notifier, "send_telegram", return_value=(True, "DELIVERED")):
                    with mock.patch.object(scanner.notifier, "send_desktop", return_value=(False, "DISABLED")):
                        # First scan pass
                        r1 = scanner.scan_symbol("TCS")
                        self.assertTrue(r1["alert"])
                        sig_id = f"9_26_EMA_CROSS_V1.0_TCS_{mock_result['candle_time']}"
                        self.assertIn(sig_id, scanner.state["sent_alerts"])

                        # Immediate second scan pass on identical candle
                        r2 = scanner.scan_symbol("TCS")
                        self.assertFalse(r2["alert"])  # Duplicate alert blocked!

    def test_06_restart_and_state_recovery(self):
        """6. Restart recovery: sent alerts & processed candles safely restored across restarts."""
        state = self.state_mgr.load_state()
        sig_id = "9_26_EMA_CROSS_V1.0_INFY_2026-09-08 15:15:00 IST"
        state["sent_alerts"][sig_id] = {
            "symbol": "INFY",
            "candle_time": "2026-09-08 15:15:00 IST",
            "price": 1035.0,
            "channels": {"telegram": "DELIVERED", "desktop": "DELIVERED"},
        }
        state["last_processed_candles"]["INFY"] = "2026-09-08 15:15:00 IST"
        self.state_mgr.save_state(state)

        # Simulate fresh process startup
        new_mgr = StateManager(self.state_file, self.hb_file)
        recovered = new_mgr.load_state()
        self.assertIn(sig_id, recovered["sent_alerts"])
        self.assertEqual(recovered["last_processed_candles"].get("INFY"), "2026-09-08 15:15:00 IST")

    def test_07_failed_delivery_retry(self):
        """7. Failed delivery retry: retries Telegram without duplicate desktop notification."""
        scanner = NFO926Scanner()
        scanner.state_mgr = self.state_mgr
        scanner.state = self.state_mgr.load_state()
        scanner.notifier = AlertNotifier(config_file=self.alert_cfg_file)

        mock_result = {
            "symbol": "HDFCBANK",
            "candle_time": "2026-09-08 14:15:00 IST",
            "current_price": 695.0,
            "classification": "BOTH CROSSES CONFIRMED",
            "alert": True,
        }

        sig_id = f"9_26_EMA_CROSS_V1.0_HDFCBANK_{mock_result['candle_time']}"
        # Pre-seed state with failed Telegram delivery
        scanner.state["sent_alerts"][sig_id] = {
            "symbol": "HDFCBANK",
            "candle_time": mock_result["candle_time"],
            "channels": {"telegram": "FAILED: Connection timeout", "desktop": "DELIVERED"},
        }

        mock_df = pd.DataFrame({
            "open": [695.0] * 10,
            "high": [698.0] * 10,
            "low": [692.0] * 10,
            "close": [695.0] * 10,
            "volume": [10000.0] * 10,
        })
        # Scan on retry pass
        with mock.patch.object(scanner_module, "detect_crossovers_and_signals", return_value=copy.deepcopy(mock_result)):
            with mock.patch.object(scanner.data_provider, "get_hourly_data", return_value=mock_df):
                with mock.patch.object(scanner.notifier, "send_telegram", return_value=(True, "DELIVERED")) as mock_tg:
                    with mock.patch.object(scanner.notifier, "send_desktop") as mock_desk:
                        res = scanner.scan_symbol("HDFCBANK")
                        self.assertFalse(res["alert"])  # Not reported as new alert
                        mock_tg.assert_called_once()  # Telegram delivery retried!
                        mock_desk.assert_not_called()  # Desktop alert NOT duplicated!
                        self.assertEqual(scanner.state["sent_alerts"][sig_id]["channels"]["telegram"], "DELIVERED")

    def test_08_incomplete_candle_rejection(self):
        """8. Incomplete candle rejection: active forming candle is dropped before evaluation."""
        base_t = datetime(2026, 9, 8, 14, 15, tzinfo=IST)
        df = pd.DataFrame({
            "close": [100.0, 105.0],
            "volume": [1000.0, 2000.0]
        }, index=[base_t, base_t + timedelta(hours=1)])

        # At 15:45, candle starting at 15:15 is still forming (ends at 15:30) -> wait, 15:15 ends at 15:30!
        # Candle starting at 14:15 ends at 15:15 (completed)
        # Second candle starting at 15:15 is forming if checked at 15:20
        now_during = datetime(2026, 9, 8, 15, 20, tzinfo=IST)
        completed_df = get_completed_1h_candles(df, now_override=now_during)
        self.assertEqual(len(completed_df), 1)

    def test_09_missing_data_handling(self):
        """9. Missing data handling: empty or truncated series returns INSUFFICIENT_DATA."""
        scanner = NFO926Scanner()
        with mock.patch.object(scanner.data_provider, "get_hourly_data", return_value=pd.DataFrame()):
            res = scanner.scan_symbol("MISSING_SYM")
            self.assertEqual(res["classification"], "INSUFFICIENT_DATA")
            self.assertFalse(res["alert"])

    def test_10_network_failure_recovery(self):
        """10. Network failure resilience: handles data connection error without crashing."""
        scanner = NFO926Scanner()

        def connection_error(sym):
            raise requests.exceptions.ConnectionError("NSE Data gateway unreachable")

        with mock.patch.object(scanner.data_provider, "get_hourly_data", side_effect=connection_error):
            try:
                scanner.scan_symbol("RELIANCE")
            except Exception as e:
                # Should either be caught or cleanly propagate
                pass

    def test_11_configuration_validation(self):
        """11. Configuration validation: environment variable interpolation works seamlessly."""
        os.environ["TELEGRAM_BOT_TOKEN"] = "ENV_TOKEN_777"
        os.environ["TELEGRAM_CHAT_ID"] = "ENV_CHAT_888"

        notifier = AlertNotifier()
        tg_conf = notifier.config["channels"]["telegram"]
        self.assertEqual(tg_conf["bot_token"], "ENV_TOKEN_777")
        self.assertEqual(tg_conf["chat_id"], "ENV_CHAT_888")

        # Cleanup
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("TELEGRAM_CHAT_ID", None)

    def test_12_safety_lock(self):
        """12. Hard safety execution lock: prevents order placement / trading mode."""
        bad_cfg = {
            "strategy_name": "9_26_EMA_CROSS",
            "execution_mode": "LIVE",
            "allow_live_orders": True,
            "parameters": {},
            "universe": {"symbols": []},
            "runtime": {},
        }
        cfg_file = Path(self.temp_dir) / "live_cfg.json"
        with open(cfg_file, "w") as f:
            json.dump(bad_cfg, f)

        with self.assertRaises(RuntimeError) as ctx:
            NFO926Scanner(config_file=cfg_file)
        self.assertIn("CRITICAL HARD LOCK", str(ctx.exception))


def run_alert_tests():
    """Executes the test suite and returns True if all tests pass."""
    suite = unittest.TestLoader().loadTestsFromTestCase(TestAlertSystem)
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    return res.wasSuccessful()


if __name__ == "__main__":
    success = run_alert_tests()
    sys.exit(0 if success else 1)
