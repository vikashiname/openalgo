"""
Alert & Notification Delivery Manager
9_26_EMA_CROSS V1.0 — Real-Time Alert System
File: backtesting/9_26_ema_cross/notifier.py

Provides delivery across:
  1. Telegram Bot (HTML formatted, retries with exponential backoff)
  2. macOS Desktop Notification (via native osascript)
  3. Console & Strategy Logger
"""

import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger("9_26_EMA_CROSS.Notifier")


def load_env_file(env_path: Optional[Path] = None):
    """Loads environment variables from .env file if present."""
    p = env_path or (Path(__file__).resolve().parent / ".env")
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip("'\"")
                        if k and k not in os.environ:
                            os.environ[k] = v
        except Exception:
            pass


load_env_file()


def resolve_env_vars(val: Any) -> Any:
    """Resolves ${VAR} or $VAR environment variables inside strings."""
    if isinstance(val, str):
        match = re.match(r"^\$\{?([A-Za-z0-9_]+)\}?$", val.strip())
        if match:
            env_key = match.group(1)
            return os.getenv(env_key, "")
        return val
    elif isinstance(val, dict):
        return {k: resolve_env_vars(v) for k, v in val.items()}
    elif isinstance(val, list):
        return [resolve_env_vars(item) for item in val]
    return val


class AlertNotifier:
    """Dispatches multi-channel notifications for 9_26_EMA_CROSS signals."""

    def __init__(self, config_file: Optional[Path] = None):
        self.config_path = config_file or (Path(__file__).resolve().parent / "alert_config.json")
        self.config = self.load_alert_config()

    def load_alert_config(self) -> Dict[str, Any]:
        """Loads alert channel settings with environment variable interpolation."""
        defaults = {
            "channels": {
                "telegram": {
                    "enabled": True,
                    "bot_token": os.getenv("TELEGRAM_BOT_TOKEN", ""),
                    "chat_id": os.getenv("TELEGRAM_CHAT_ID", ""),
                    "retry_attempts": 3,
                    "retry_backoff_seconds": 2.0,
                    "timeout_seconds": 10,
                },
                "desktop": {
                    "enabled": True,
                    "sound": "Submarine",
                },
                "console": {
                    "enabled": True,
                },
            },
            "filtering": {
                "deduplicate_by_candle": True,
                "max_alert_history": 1000,
            },
        }

        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    resolved = resolve_env_vars(raw)
                    for sec in ["channels", "filtering"]:
                        if sec in resolved:
                            defaults[sec].update(resolved[sec])
            except Exception as e:
                logger.warning(f"Failed to parse {self.config_path}: {e}. Using defaults.")

        # Ensure environment variables take precedence if set
        tg_conf = defaults["channels"]["telegram"]
        if os.getenv("TELEGRAM_BOT_TOKEN"):
            tg_conf["bot_token"] = os.getenv("TELEGRAM_BOT_TOKEN")
        if os.getenv("TELEGRAM_CHAT_ID"):
            tg_conf["chat_id"] = os.getenv("TELEGRAM_CHAT_ID")

        return defaults

    @staticmethod
    def format_telegram_alert(signal_data: Dict[str, Any]) -> str:
        """Formats signal data into a structured HTML message for Telegram."""
        sym = signal_data.get("symbol", "UNKNOWN")
        ctime = str(signal_data.get("candle_time", "N/A"))
        px = signal_data.get("current_price", 0.0)
        ema9 = signal_data.get("ema9", 0.0)
        ema26 = signal_data.get("ema26", 0.0)
        dist = signal_data.get("dist_ema26_pct", 0.0)
        macd = signal_data.get("macd", 0.0)
        sig = signal_data.get("macd_signal", 0.0)
        rvol = signal_data.get("prior_rvol", signal_data.get("rvol", 1.0))
        d_close = signal_data.get("daily_close", 0.0)
        d_ema50 = signal_data.get("daily_ema50", 0.0)
        sep = signal_data.get("crossover_separation", 0)
        ema_x = str(signal_data.get("ema_cross_time") or "N/A")
        macd_x = str(signal_data.get("macd_cross_time") or "N/A")

        seq_type = "SAME_CANDLE" if sep == 0 else "SEQUENTIAL_CROSS"

        direction = signal_data.get("direction", "LONG").upper()
        is_short = (direction == "SHORT")

        if is_short:
            header = "🔻 <b>BEARISH SIGNAL — PAPER / INFORMATIONAL ONLY</b>\n\n"
            dir_label = "SHORT (BEARISH)"
            regime_comp = f"Daily Close ₹{d_close:,.2f} < Daily EMA 50 ₹{d_ema50:,.2f}"
            ema_label = "EMA 9/26 Bearish Cross Time"
            macd_label = "MACD Bearish Cross Time"
        else:
            header = "🚨 <b>BULLISH SIGNAL — PAPER / INFORMATIONAL ONLY</b>\n\n"
            dir_label = "LONG (BULLISH)"
            regime_comp = f"Daily Close ₹{d_close:,.2f} > Daily EMA 50 ₹{d_ema50:,.2f}"
            ema_label = "EMA 9/26 Bullish Cross Time"
            macd_label = "MACD Bullish Cross Time"

        msg = (
            f"{header}"
            f"<b>Strategy:</b> 9/26 EMA CROSS V1.0\n"
            f"<b>Direction:</b> <b>{dir_label}</b>\n"
            f"<b>Exchange/Instrument:</b> NFO Stock Futures\n"
            f"<b>Symbol:</b> <code>{sym}</code>\n"
            f"<b>Signal Timestamp:</b> {ctime}\n"
            f"<b>Timeframe:</b> 1-Hour Completed Candle\n"
            f"<b>Signal Price:</b> ₹{px:,.2f}\n\n"
            "<b>📊 Technical Indicators:</b>\n"
            f"• EMA 9: ₹{ema9:,.2f}\n"
            f"• EMA 26: ₹{ema26:,.2f} ({dist:+.2f}%)\n"
            f"• MACD Line: {macd:.2f}\n"
            f"• MACD Signal: {sig:.2f}\n"
            f"• Prior Candle RVOL: <b>{rvol:.2f}</b> (Gate: ≥ 0.80)\n"
            f"• Daily Macro Regime: {regime_comp}\n\n"
            "<b>⚡ Confirmation Details:</b>\n"
            f"• Sequence: {seq_type} (Separation: {sep} completed candle{'s' if sep != 1 else ''})\n"
            f"• {ema_label}: {ema_x}\n"
            f"• {macd_label}: {macd_x}\n\n"
            "⚠️ <i>Notice: Informational / Paper screening alert only. This does not constitute "
            "financial advice, trade recommendation, or guaranteed execution. Live orders are strictly prohibited.</i>"
        )
        return msg

    @staticmethod
    def format_desktop_alert(signal_data: Dict[str, Any]) -> Tuple[str, str]:
        """Formats brief title and message body for macOS desktop notifications."""
        sym = signal_data.get("symbol", "UNKNOWN")
        px = signal_data.get("current_price", 0.0)
        rvol = signal_data.get("prior_rvol", 1.0)
        sep = signal_data.get("crossover_separation", 0)
        direction = signal_data.get("direction", "LONG").upper()
        dir_tag = "[SHORT]" if direction == "SHORT" else "[LONG]"
        flavor = "Bearish" if direction == "SHORT" else "Bullish"

        title = f"9/26 EMA CROSS {dir_tag}: {sym} @ ₹{px:,.2f}"
        msg = f"{flavor} Cross Confirmed (Sep: {sep} bars, RVOL: {rvol:.2f}) [PAPER ONLY]"
        return title, msg

    def send_telegram(self, text: str) -> Tuple[bool, str]:
        """Dispatches HTML message to configured Telegram chat with retry backoff."""
        tg_conf = self.config["channels"].get("telegram", {})
        if not tg_conf.get("enabled", True):
            return False, "DISABLED"

        token = tg_conf.get("bot_token", "").strip()
        chat_id = tg_conf.get("chat_id", "").strip()

        if not token or not chat_id or token.startswith("${") or chat_id.startswith("${"):
            return False, "NOT_CONFIGURED"

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        retries = tg_conf.get("retry_attempts", 3)
        backoff = tg_conf.get("retry_backoff_seconds", 2.0)
        timeout = tg_conf.get("timeout_seconds", 10)

        last_error = ""
        for attempt in range(1, retries + 1):
            try:
                resp = requests.post(url, json=payload, timeout=timeout)
                if resp.status_code == 200:
                    logger.info("Telegram alert delivered successfully.")
                    return True, "DELIVERED"
                else:
                    last_error = f"HTTP {resp.status_code}: {resp.text}"
                    logger.warning(f"Telegram delivery attempt {attempt}/{retries} failed: {last_error}")
            except Exception as e:
                last_error = str(e)
                logger.warning(f"Telegram delivery attempt {attempt}/{retries} network error: {last_error}")

            if attempt < retries:
                time.sleep(backoff * attempt)

        return False, f"FAILED: {last_error}"

    def send_desktop(self, title: str, message: str) -> Tuple[bool, str]:
        """Triggers native macOS desktop notification via osascript (Disabled: Telegram only)."""
        desk_conf = self.config["channels"].get("desktop", {})
        # Strictly disabled by default; Telegram only
        if not desk_conf.get("enabled", False) or not os.getenv("ENABLE_DESKTOP_NOTIFICATIONS", "false").lower() in ("true", "1"):
            return False, "DISABLED"

        if subprocess.run(["which", "osascript"], capture_output=True).returncode != 0:
            return False, "NOT_SUPPORTED"

        sound = desk_conf.get("sound", "Submarine")
        t_esc = title.replace('"', '\\"')
        m_esc = message.replace('"', '\\"')
        script = f'display notification "{m_esc}" with title "{t_esc}" sound name "{sound}"'

        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return True, "DELIVERED"
            else:
                return False, f"FAILED: {res.stderr.strip()}"
        except Exception as e:
            return False, f"FAILED: {e}"

    def notify(self, signal_data: Dict[str, Any]) -> Dict[str, str]:
        """Dispatches alert across all enabled channels and reports status."""
        delivery_results = {}

        # 1. Console & Logger
        if self.config["channels"].get("console", {}).get("enabled", True):
            sym = signal_data.get("symbol")
            px = signal_data.get("current_price", 0.0)
            logger.info(f"🔔 [BULLISH SIGNAL] {sym} @ ₹{px:,.2f} | Prior RVOL: {signal_data.get('prior_rvol', 0.0):.2f}")
            delivery_results["console"] = "DELIVERED"

        # 2. Telegram Bot
        tg_text = self.format_telegram_alert(signal_data)
        ok_tg, msg_tg = self.send_telegram(tg_text)
        delivery_results["telegram"] = msg_tg
        if msg_tg == "NOT_CONFIGURED":
            logger.info("ℹ️ Telegram notifications are not configured (TELEGRAM_BOT_TOKEN / CHAT_ID not set).")

        # 3. macOS Desktop Notification
        d_title, d_msg = self.format_desktop_alert(signal_data)
        ok_desk, msg_desk = self.send_desktop(d_title, d_msg)
        delivery_results["desktop"] = msg_desk

        return delivery_results

    def send_test_alert(self) -> Dict[str, str]:
        """Dispatches a mock test alert across all channels to verify delivery."""
        mock_data = {
            "symbol": "RELIANCE",
            "candle_time": datetime.now().strftime("%Y-%m-%d %H:15:00 IST"),
            "current_price": 1285.50,
            "ema9": 1286.00,
            "ema26": 1280.00,
            "dist_ema26_pct": 0.43,
            "macd": 2.50,
            "macd_signal": 1.80,
            "prior_rvol": 1.25,
            "daily_close": 1290.00,
            "daily_ema50": 1260.00,
            "crossover_separation": 0,
            "ema_cross_time": datetime.now().strftime("%Y-%m-%d %H:15:00"),
            "macd_cross_time": datetime.now().strftime("%Y-%m-%d %H:15:00"),
        }
        logger.info("Dispatching TEST ALERT across all configured channels...")
        return self.notify(mock_data)
