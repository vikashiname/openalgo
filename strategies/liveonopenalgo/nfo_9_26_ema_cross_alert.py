#!/usr/bin/env python3
"""
================================================================================
OPENALGO SCANNER STRATEGY: NFO 9/26 EMA CROSS REAL-TIME ALERT SYSTEM (1-HOUR)
================================================================================
Strategy Identifier  : NFO_9_26_EMA_CROSS_ALERT
Target Universe      : Complete NFO Stock Futures Universe (206 Equities)
Exchange             : NFO / NSE
Timeframe            : 1-Hour (Completed Candles Only)
Direction            : DUAL (LONG & SHORT)
Delivery Channel     : Telegram Bot Only (Desktop Notifications Disabled)
Execution Mode       : STRICT SCANNER_ONLY (Zero Broker Order Execution)
================================================================================
Operational Philosophy:
  - Detects institutional 1H momentum inflection using 9 EMA & 26 EMA crossovers
    synchronized with MACD (12, 26, 9) signal crossovers within a 2-candle window.
  - Prior 1-Hour candle Relative Volume (RVOL) >= 0.80 ensures volume participation.
  - Daily Macro 50 EMA Regime Filter ensures alignment with the primary trend:
      * LONG : Daily Close > Daily EMA 50
      * SHORT: Daily Close < Daily EMA 50
  - Strictly alert-only. NEVER touches broker order APIs or modifies positions.
================================================================================
"""

import os
import sys
import json
import time
import signal
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

from logging.handlers import RotatingFileHandler
import pytz
import requests
import numpy as np
import pandas as pd

# ==============================================================================
# CONFIGURATION & CONSTANTS
# ==============================================================================
STRATEGY_ID = "nfo_9_26_ema_cross_alert"
STRATEGY_NAME = "9/26 EMA Cross Alert (1H NFO)"
IST = pytz.timezone("Asia/Kolkata")

# Strategy Parameters (Certified Baseline V1.0)
FAST_EMA_PERIOD = 9
SLOW_EMA_PERIOD = 26
MACD_FAST_PERIOD = 12
MACD_SLOW_PERIOD = 26
MACD_SIGNAL_PERIOD = 9
CONFIRMATION_WINDOW_CANDLES = 2
MIN_PRIOR_RVOL = 0.80
DAILY_EMA_PERIOD = 50
RVOL_SMA_PERIOD = 20
ENFORCE_SAME_DAY_ALERT = os.getenv("ENFORCE_SAME_DAY_ALERT", "true").lower() in ("true", "1", "yes")

# Full Active NFO Stock Futures Universe (206 Single-Stock Instruments)
NFO_UNIVERSE = [
    "360ONE", "ABB", "ABCAPITAL", "ADANIENSOL", "ADANIENT", "ADANIGREEN", "ADANIPORTS",
    "ADANIPOWER", "ALKEM", "AMBER", "AMBUJACEM", "ANGELONE", "APLAPOLLO", "APOLLOHOSP",
    "ASHOKLEY", "ASIANPAINT", "ASTRAL", "AUBANK", "AUROPHARMA", "AXISBANK", "BAJAJ-AUTO",
    "BAJAJFINSV", "BAJAJHLDNG", "BAJFINANCE", "BANDHANBNK", "BANKBARODA", "BANKINDIA",
    "BDL", "BEL", "BHARATFORG", "BHARTIARTL", "BHEL", "BIOCON", "BLUESTARCO", "BOSCHLTD",
    "BPCL", "BRITANNIA", "BSE", "CAMS", "CANBK", "CDSL", "CGPOWER", "CHOLAFIN", "CIPLA",
    "COALINDIA", "COCHINSHIP", "COFORGE", "COLPAL", "CONCOR", "CROMPTON", "CUMMINSIND",
    "DABUR", "DELHIVERY", "DIVISLAB", "DIXON", "DLF", "DMART", "DRREDDY", "EICHERMOT",
    "ETERNAL", "FEDERALBNK", "FORCEMOT", "FORTIS", "GAIL", "GLENMARK", "GMRAIRPORT",
    "GODFRYPHLP", "GODREJCP", "GODREJPROP", "GRASIM", "HAL", "HAVELLS", "HCLTECH",
    "HDFCAMC", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDPETRO", "HINDUNILVR",
    "HINDZINC", "HYUNDAI", "ICICIBANK", "ICICIGI", "ICICIPRULI", "IDEA", "IDFCFIRSTB",
    "IEX", "INDHOTEL", "INDIANB", "INDIGO", "INDUSINDBK", "INDUSTOWER", "INFY", "INOXWIND",
    "IOC", "IREDA", "IRFC", "ITC", "JINDALSTEL", "JIOFIN", "JSWENERGY", "JSWSTEEL",
    "JUBLFOOD", "KALYANKJIL", "KAYNES", "KEI", "KFINTECH", "KOTAKBANK", "KPITTECH",
    "LAURUSLABS", "LICHSGFIN", "LICI", "LODHA", "LT", "LTF", "LTM", "LUPIN", "M&M",
    "MANAPPURAM", "MANKIND", "MARICO", "MARUTI", "MAXHEALTH", "MAZDOCK", "MCX", "MFSL",
    "MOTHERSON", "MOTILALOFS", "MPHASIS", "MUTHOOTFIN", "NAM-INDIA", "NATIONALUM",
    "NAUKRI", "NBCC", "NESTLEIND", "NHPC", "NMDC", "NTPC", "NYKAA", "OBEROIRLTY",
    "OFSS", "OIL", "ONGC", "PAGEIND", "PATANJALI", "PAYTM", "PERSISTENT", "PETRONET",
    "PFC", "PGEL", "PHOENIXLTD", "PIDILITIND", "PIIND", "PNB", "PNBHOUSING", "POLICYBZR",
    "POLYCAB", "POWERGRID", "POWERINDIA", "PREMIERENE", "PRESTIGE", "RBLBANK", "RECLTD",
    "RELIANCE", "RVNL", "SAGILITY", "SAIL", "SBICARD", "SBILIFE", "SBIN", "SHREECEM",
    "SHRIRAMFIN", "SIEMENS", "SOLARINDS", "SONACOMS", "SRF", "SUNPHARMA", "SUPREMEIND",
    "SUZLON", "SWIGGY", "TATACONSUM", "TATAELXSI", "TATAPOWER", "TATASTEEL", "TCS",
    "TECHM", "TIINDIA", "TITAN", "TMPV", "TORNTPHARM", "TRENT", "TVSMOTOR", "ULTRACEMCO",
    "UNIONBANK", "UNITDSPR", "UNOMINDA", "UPL", "VBL", "VEDL", "VMM", "VOLTAS",
    "WAAREEENER", "WIPRO", "YESBANK", "ZYDUSLIFE"
]

# Set up logging (stdout + rotating file log)
_LOG_DIR = Path(__file__).resolve().parent.parent.parent / "log" / "strategies"
LOG_FILE_PATH = Path(os.getenv("LOG_FILE", _LOG_DIR / "nfo_9_26_ema_cross_alert.log"))
_LOG_HANDLERS: List[logging.Handler] = [logging.StreamHandler(sys.stdout)]
try:
    LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _LOG_HANDLERS.append(
        RotatingFileHandler(str(LOG_FILE_PATH), maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    )
except Exception as _log_err:
    print(f"Warning: Could not initialize file log at {LOG_FILE_PATH}: {_log_err}", file=sys.stderr)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [9_26_EMA_CROSS] %(message)s",
    handlers=_LOG_HANDLERS,
)
logger = logging.getLogger("9_26_EMA_CROSS")

# Global stop flag for graceful termination
_RUNNING = True

def handle_shutdown(signum, frame):
    """Graceful termination handler for SIGINT/SIGTERM from OpenAlgo."""
    global _RUNNING
    sig_name = "SIGTERM" if signum == signal.SIGTERM else "SIGINT"
    logger.info(f"Received {sig_name}. Initiating graceful shutdown...")
    _RUNNING = False

signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


# ==============================================================================
# ENVIRONMENT & CREDENTIAL RESOLUTION
# ==============================================================================
def resolve_credentials() -> Tuple[str, str, str, str]:
    """
    Resolves OpenAlgo Host, API Key, Telegram Bot Token, and Chat ID.
    Checks environment variables first, then known .env files.
    """
    host = os.getenv("OPENALGO_HOST", "http://127.0.0.1:5000").rstrip("/")
    api_key = os.getenv("OPENALGO_API_KEY", "")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

    # Search potential .env files
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent / ".env",
        Path("/opt/9_26_ema_cross/.env"),
        Path("/opt/openalgo/.env"),
    ]
    for env_file in candidates:
        if env_file.exists():
            try:
                with open(env_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            k = k.strip()
                            v = v.strip().strip("'\"")
                            if k == "TELEGRAM_BOT_TOKEN" and not bot_token:
                                bot_token = v
                            elif k == "TELEGRAM_CHAT_ID" and not chat_id:
                                chat_id = v
                            elif k == "OPENALGO_API_KEY" and not api_key:
                                api_key = v
                            elif k == "OPENALGO_HOST" and host == "http://127.0.0.1:5000":
                                host = v.rstrip("/")
            except Exception as e:
                logger.debug(f"Could not read {env_file}: {e}")

    if not bot_token or not chat_id:
        logger.warning("Telegram credentials (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) not configured in env or .env; alerts disabled.")

    return host, api_key, bot_token, chat_id


# ==============================================================================
# TELEGRAM NOTIFIER
# ==============================================================================
class TelegramNotifier:
    """Dispatches real-time Telegram notifications with automatic retry backoff."""

    def __init__(self, bot_token: str, chat_id: str):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.session = requests.Session()

    def send_message(self, text: str, max_retries: int = 3) -> bool:
        """Sends an HTML formatted message to Telegram with retry backoff."""
        if not self.bot_token or not self.chat_id:
            logger.warning("Telegram credentials not configured. Skipping alert.")
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        for attempt in range(1, max_retries + 1):
            try:
                resp = self.session.post(url, json=payload, timeout=10)
                if resp.status_code == 200:
                    logger.info("Telegram notification delivered successfully.")
                    return True
                else:
                    logger.warning(f"Telegram API responded with {resp.status_code}: {resp.text} (attempt {attempt}/{max_retries})")
            except Exception as e:
                logger.warning(f"Telegram network error: {e} (attempt {attempt}/{max_retries})")
            
            if attempt < max_retries:
                time.sleep(2.0 * attempt)

        return False

    def send_signal_alert(self, sig: Dict[str, Any]) -> bool:
        """Formats and sends a dual-direction (LONG or SHORT) Telegram alert."""
        direction = sig.get("direction", "LONG").upper()
        sym = sig.get("symbol", "UNKNOWN")
        px = sig.get("current_price", 0.0)
        ctime = str(sig.get("candle_time", "N/A"))
        ema9 = sig.get("ema9", 0.0)
        ema26 = sig.get("ema26", 0.0)
        dist = sig.get("dist_ema26_pct", 0.0)
        macd = sig.get("macd", 0.0)
        sig_val = sig.get("macd_signal", 0.0)
        rvol = sig.get("prior_rvol", 1.0)
        d_close = sig.get("daily_close", 0.0)
        d_ema50 = sig.get("daily_ema50", 0.0)
        sep = sig.get("crossover_separation", 0)
        ema_x = str(sig.get("ema_cross_time") or "N/A")
        macd_x = str(sig.get("macd_cross_time") or "N/A")

        seq_type = "SAME_CANDLE" if sep == 0 else "SEQUENTIAL_CROSS"

        if direction == "SHORT":
            header = "🔻 <b>BEARISH SIGNAL — 9/26 EMA CROSS</b>\n\n"
            dir_label = "SHORT (BEARISH)"
            regime_comp = f"Daily Close ₹{d_close:,.2f} &lt; Daily EMA 50 ₹{d_ema50:,.2f}"
            ema_label = "EMA 9/26 Bearish Cross Time"
            macd_label = "MACD Bearish Cross Time"
        else:
            header = "🚨 <b>BULLISH SIGNAL — 9/26 EMA CROSS</b>\n\n"
            dir_label = "LONG (BULLISH)"
            regime_comp = f"Daily Close ₹{d_close:,.2f} &gt; Daily EMA 50 ₹{d_ema50:,.2f}"
            ema_label = "EMA 9/26 Bullish Cross Time"
            macd_label = "MACD Bullish Cross Time"

        clv_val = sig.get("clv")
        wick_val = sig.get("rejection_wick_ratio")
        candle_detail = ""
        if clv_val is not None and wick_val is not None:
            wick_side = "Upper Rejection" if direction == "LONG" else "Lower Rejection"
            candle_detail = f"• Candle Quality: CLV <b>{clv_val:.2f}</b> | {wick_side} Wick: <b>{wick_val:.1%}</b> (Gate: ≤ 50%)\n"

        msg = (
            f"{header}"
            f"<b>Strategy:</b> 9/26 EMA CROSS V1.0\n"
            f"<b>Direction:</b> <b>{dir_label}</b>\n"
            f"<b>Exchange/Universe:</b> NFO Stock Futures (206 Shares)\n"
            f"<b>Symbol:</b> <code>{sym}</code>\n"
            f"<b>Signal Timestamp:</b> {ctime}\n"
            f"<b>Timeframe:</b> 1-Hour Completed Candle\n"
            f"<b>Signal Price:</b> ₹{px:,.2f}\n\n"
            "<b>📊 Technical Indicators:</b>\n"
            f"• EMA 9: ₹{ema9:,.2f}\n"
            f"• EMA 26: ₹{ema26:,.2f} ({dist:+.2f}%)\n"
            f"• MACD Line: {macd:.2f}\n"
            f"• MACD Signal: {sig_val:.2f}\n"
            f"• Prior Candle RVOL: <b>{rvol:.2f}</b> (Gate: ≥ 0.80)\n"
            f"• Daily Macro Regime: {regime_comp}\n"
            f"{candle_detail}\n"
            "<b>⚡ Confirmation Details:</b>\n"
            f"• Sequence: {seq_type} (Separation: {sep} completed candle{'s' if sep != 1 else ''})\n"
            f"• {ema_label}: {ema_x}\n"
            f"• {macd_label}: {macd_x}\n\n"
            "🛡️ <i>Operational Notice: Real-time Telegram alert only. Live automated orders "
            "are disabled by strategy safety lock.</i>"
        )
        return self.send_message(msg)


# ==============================================================================
# TECHNICAL INDICATOR ENGINE
# ==============================================================================
def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Computes lookahead-free EMA, MACD, RVOL, and Daily Macro 50 EMA on 1H OHLCV."""
    if df.empty or len(df) < 5:
        return df

    out = df.copy()
    col_map = {c: c.lower() for c in out.columns}
    out = out.rename(columns=col_map)

    close = out["close"].astype(float)
    volume = out["volume"].astype(float)

    # 1. 9 EMA and 26 EMA
    out["ema9"] = close.ewm(span=FAST_EMA_PERIOD, adjust=False).mean()
    out["ema26"] = close.ewm(span=SLOW_EMA_PERIOD, adjust=False).mean()

    # 2. MACD (12, 26, 9)
    out["ema12"] = close.ewm(span=MACD_FAST_PERIOD, adjust=False).mean()
    out["ema26_macd"] = close.ewm(span=MACD_SLOW_PERIOD, adjust=False).mean()
    out["macd"] = out["ema12"] - out["ema26_macd"]
    out["macd_signal"] = out["macd"].ewm(span=MACD_SIGNAL_PERIOD, adjust=False).mean()
    out["macd_histogram"] = out["macd"] - out["macd_signal"]

    # 3. RVOL on 20-period volume SMA
    vol_prior_sma = volume.shift(1).rolling(RVOL_SMA_PERIOD, min_periods=1).mean().fillna(volume)
    out["rvol"] = np.where(vol_prior_sma > 0, volume / vol_prior_sma, 1.0)
    out["rvol_prior"] = out["rvol"].shift(1).fillna(1.0)

    # 4. ATR 14 (Lookahead-free)
    high = out["high"].astype(float)
    low = out["low"].astype(float)
    prev_close = close.shift(1)
    tr = np.maximum(high - low, np.maximum((high - prev_close).abs(), (low - prev_close).abs()))
    out["atr14"] = tr.rolling(14, min_periods=5).mean().bfill()

    # 5. Daily Macro 50 EMA (Lookahead-free)
    try:
        if isinstance(out.index, pd.DatetimeIndex):
            daily = out.resample("1D").agg({"close": "last"}).dropna()
            daily["daily_ema_50"] = daily["close"].ewm(span=DAILY_EMA_PERIOD, adjust=False).mean()
            daily_shifted = daily.shift(1)
            date_key = out.index.normalize()
            out["daily_close"] = date_key.map(daily_shifted["close"]).ffill().bfill()
            out["daily_ema_50"] = date_key.map(daily_shifted["daily_ema_50"]).ffill().bfill()
            out["daily_ema50"] = out["daily_ema_50"]
        else:
            out["daily_close"] = close.shift(7).bfill()
            out["daily_ema_50"] = close.ewm(span=DAILY_EMA_PERIOD * 7, adjust=False).mean().shift(7).bfill()
            out["daily_ema50"] = out["daily_ema_50"]
    except Exception:
        out["daily_close"] = close.shift(7).bfill()
        out["daily_ema_50"] = close.ewm(span=DAILY_EMA_PERIOD * 7, adjust=False).mean().shift(7).bfill()
        out["daily_ema50"] = out["daily_ema_50"]

    out["dist_ema26_pct"] = np.where(out["ema26"] > 0, ((close - out["ema26"]) / out["ema26"]) * 100.0, 0.0)
    return out


def evaluate_candle_and_wick_filter(
    bar: pd.Series,
    atr14: float,
    direction: str = "LONG"
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Evaluates candle quality, range sufficiency, close location value (CLV),
    and rejection wick threshold for 9/26 EMA Cross alerts.
    
    Rules:
      Bullish ('LONG'):
        - Bullish Candle: close > open (Doji rejected)
        - Candle Range: (high - low) >= 0.25 * atr14 (micro-candles rejected)
        - Close Location Value: CLV = (close - low) / (high - low) >= 0.40
        - Upper Rejection Wick: upper_wick = (high - close) <= 0.50 * candle_range
        
      Bearish ('SHORT'):
        - Bearish Candle: close < open (Doji rejected)
        - Candle Range: (high - low) >= 0.25 * atr14 (micro-candles rejected)
        - Close Location Value: CLV = (close - low) / (high - low) <= 0.60
        - Lower Rejection Wick: lower_wick = (close - low) <= 0.50 * candle_range
        
      Edge Cases & Fail-Closed:
        - If high == low (zero range): REJECT (ZERO_RANGE_CANDLE)
        - If atr14 <= 0 or NaN: REJECT (INVALID_ATR)
        - If OHLC missing or NaN: REJECT (MISSING_OHLC)
        - If open/close outside high/low: REJECT (DATA_ANOMALY)
    """
    direction_upper = direction.upper().strip()

    for col in ["open", "high", "low", "close"]:
        if col not in bar or pd.isna(bar[col]):
            return False, f"MISSING_OHLC (Bar missing or NaN for '{col}')", {}

    if atr14 is None or pd.isna(atr14) or atr14 <= 0:
        return False, f"INVALID_ATR ({atr14})", {}

    open_px = float(bar["open"])
    high_px = float(bar["high"])
    low_px = float(bar["low"])
    close_px = float(bar["close"])

    candle_range = high_px - low_px

    # Zero range check
    if candle_range <= 0.0:
        return False, f"ZERO_RANGE_CANDLE (High: {high_px} == Low: {low_px})", {}

    # Data anomaly check
    if close_px < low_px or close_px > high_px or open_px < low_px or open_px > high_px:
        return False, "DATA_ANOMALY (Open/Close outside High-Low range)", {}

    # Minimum candle range: >= 0.25 * ATR14
    min_required_range = 0.25 * atr14
    if candle_range < min_required_range:
        return False, f"MICRO_CANDLE_RANGE (Range ₹{candle_range:,.2f} < 0.25*ATR14 ₹{min_required_range:,.2f})", {
            "candle_range": candle_range, "min_required_range": min_required_range
        }

    clv = (close_px - low_px) / candle_range

    if direction_upper == "LONG":
        # 1. Bullish candle requirement (close > open; doji rejected)
        if close_px <= open_px:
            return False, f"BEARISH_OR_DOJI_CANDLE (Close ₹{close_px:,.2f} <= Open ₹{open_px:,.2f})", {
                "close": close_px, "open": open_px
            }

        # 2. CLV threshold: >= 0.40
        if clv < 0.40:
            return False, f"WEAK_CLV ({clv:.3f} < 0.40 threshold, closed in lower 60% of bar)", {
                "clv": clv, "candle_range": candle_range
            }

        # 3. Upper rejection wick: upper_wick <= 0.50 * candle_range
        upper_wick = high_px - close_px
        upper_wick_ratio = upper_wick / candle_range
        if upper_wick_ratio > 0.50:
            return False, f"EXCESSIVE_UPPER_REJECTION_WICK ({upper_wick_ratio:.1%} > 50% of range)", {
                "upper_wick": upper_wick, "upper_wick_ratio": upper_wick_ratio, "clv": clv
            }

        metadata = {
            "direction": "LONG",
            "open": open_px, "high": high_px, "low": low_px, "close": close_px,
            "candle_range": candle_range,
            "clv": round(clv, 4),
            "rejection_wick": round(upper_wick, 4),
            "rejection_wick_ratio": round(upper_wick_ratio, 4),
            "atr14": round(atr14, 4),
        }
        return True, "PASSED_CANDLE_QUALITY_AND_WICK", metadata

    elif direction_upper == "SHORT":
        # 1. Bearish candle requirement (close < open; doji rejected)
        if close_px >= open_px:
            return False, f"BULLISH_OR_DOJI_CANDLE (Close ₹{close_px:,.2f} >= Open ₹{open_px:,.2f})", {
                "close": close_px, "open": open_px
            }

        # 2. CLV threshold: <= 0.60
        if clv > 0.60:
            return False, f"WEAK_CLV ({clv:.3f} > 0.60 threshold, closed in upper 40% of bar)", {
                "clv": clv, "candle_range": candle_range
            }

        # 3. Lower rejection wick: lower_wick <= 0.50 * candle_range
        lower_wick = close_px - low_px
        lower_wick_ratio = lower_wick / candle_range
        if lower_wick_ratio > 0.50:
            return False, f"EXCESSIVE_LOWER_REJECTION_WICK ({lower_wick_ratio:.1%} > 50% of range)", {
                "lower_wick": lower_wick, "lower_wick_ratio": lower_wick_ratio, "clv": clv
            }

        metadata = {
            "direction": "SHORT",
            "open": open_px, "high": high_px, "low": low_px, "close": close_px,
            "candle_range": candle_range,
            "clv": round(clv, 4),
            "rejection_wick": round(lower_wick, 4),
            "rejection_wick_ratio": round(lower_wick_ratio, 4),
            "atr14": round(atr14, 4),
        }
        return True, "PASSED_CANDLE_QUALITY_AND_WICK", metadata

    else:
        return False, f"INVALID_DIRECTION ({direction})", {}


def compute_heikin_ashi(df: pd.DataFrame) -> pd.DataFrame:
    """
    Constructs Heikin-Ashi candles and strength metrics from standard 1H OHLCV.
    Chronologically sound, recursive lookahead-free calculation.
    
    Formulas:
      HA_Close = (Open + High + Low + Close) / 4.0
      HA_Open[0] = (Open[0] + Close[0]) / 2.0
      HA_Open[i] = (HA_Open[i-1] + HA_Close[i-1]) / 2.0
      HA_High[i] = max(High[i], HA_Open[i], HA_Close[i])
      HA_Low[i] = min(Low[i], HA_Open[i], HA_Close[i])
    """
    if df is None or df.empty or len(df) < 1:
        return pd.DataFrame()

    out = df.copy()
    col_map = {c: c.lower() for c in out.columns}
    out = out.rename(columns=col_map)

    required = ["open", "high", "low", "close"]
    for req in required:
        if req not in out.columns:
            return pd.DataFrame()

    o = out["open"].astype(float).values
    h = out["high"].astype(float).values
    l = out["low"].astype(float).values
    c = out["close"].astype(float).values
    n = len(df)

    ha_close = (o + h + l + c) / 4.0
    ha_open = np.zeros(n, dtype=float)
    ha_high = np.zeros(n, dtype=float)
    ha_low = np.zeros(n, dtype=float)

    if n > 0:
        ha_open[0] = (o[0] + c[0]) / 2.0
        ha_high[0] = max(h[0], ha_open[0], ha_close[0])
        ha_low[0] = min(l[0], ha_open[0], ha_close[0])

        for i in range(1, n):
            ha_open[i] = (ha_open[i - 1] + ha_close[i - 1]) / 2.0
            ha_high[i] = max(h[i], ha_open[i], ha_close[i])
            ha_low[i] = min(l[i], ha_open[i], ha_close[i])

    out["ha_open"] = ha_open
    out["ha_high"] = ha_high
    out["ha_low"] = ha_low
    out["ha_close"] = ha_close

    ha_range = ha_high - ha_low
    out["ha_range"] = ha_range
    ha_body = np.abs(ha_close - ha_open)
    out["ha_body"] = ha_body
    out["ha_body_ratio"] = np.where(ha_range > 0, ha_body / ha_range, 0.0)

    # Opposing wick calculation:
    # For bullish: lower wick is opposing (ha_open - ha_low)
    # For bearish: upper wick is opposing (ha_high - ha_open)
    is_bull = ha_close > ha_open
    is_bear = ha_close < ha_open
    opposing_wick = np.where(
        is_bull,
        ha_open - ha_low,
        np.where(is_bear, ha_high - ha_open, 0.0)
    )
    out["ha_opposing_wick"] = opposing_wick
    out["ha_opposing_wick_ratio"] = np.where(ha_range > 0, opposing_wick / ha_range, 0.0)

    return out


def evaluate_heikin_ashi_filter(
    df_ha: pd.DataFrame,
    direction: str = "LONG",
    variant: str = "HA-1"
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Evaluates Heikin-Ashi trend confirmation.
    
    Variants:
      - 'HA-1': One-candle confirmation:
          LONG:  HA_Close[-1] > HA_Open[-1] (Doji rejected)
          SHORT: HA_Close[-1] < HA_Open[-1] (Doji rejected)
      - 'HA-2': Two-consecutive-candle confirmation:
          LONG:  HA_Close[-1] > HA_Open[-1] AND HA_Close[-2] > HA_Open[-2]
          SHORT: HA_Close[-1] < HA_Open[-1] AND HA_Close[-2] < HA_Open[-2]
          Must use two distinct completed hourly candles (no duplicates).
    """
    if df_ha is None or df_ha.empty:
        return False, "EMPTY_HA_DATA", {}

    var_upper = variant.upper().strip()
    dir_upper = direction.upper().strip()

    req_bars = 2 if var_upper == "HA-2" else 1
    if len(df_ha) < req_bars:
        return False, f"INSUFFICIENT_HA_BARS (Need {req_bars}, got {len(df_ha)})", {}

    # Check for duplicate timestamps in HA-2
    if var_upper == "HA-2":
        t1 = df_ha.index[-1]
        t2 = df_ha.index[-2]
        if t1 == t2:
            return False, "DUPLICATE_CANDLE_TIMESTAMP_REJECTED", {}

    last_ha = df_ha.iloc[-1]
    for col in ["ha_open", "ha_high", "ha_low", "ha_close"]:
        if col not in last_ha or pd.isna(last_ha[col]):
            return False, f"MISSING_HA_FIELD ({col})", {}

    c1_open = float(last_ha["ha_open"])
    c1_close = float(last_ha["ha_close"])
    c1_range = float(last_ha.get("ha_range", 0.0))
    c1_body = float(last_ha.get("ha_body", 0.0))
    c1_body_ratio = float(last_ha.get("ha_body_ratio", 0.0))
    c1_opp_wick = float(last_ha.get("ha_opposing_wick", 0.0))
    c1_opp_ratio = float(last_ha.get("ha_opposing_wick_ratio", 0.0))

    meta = {
        "variant": var_upper,
        "direction": dir_upper,
        "c1_ha_open": c1_open,
        "c1_ha_close": c1_close,
        "c1_ha_range": c1_range,
        "c1_ha_body": c1_body,
        "c1_ha_body_ratio": round(c1_body_ratio, 4),
        "c1_ha_opp_wick": c1_opp_wick,
        "c1_ha_opp_ratio": round(c1_opp_ratio, 4),
    }

    if var_upper == "HA-1":
        if dir_upper == "LONG":
            if c1_close <= c1_open:
                return False, f"HA1_REJECT_BULLISH (HA_Close {c1_close:.2f} <= HA_Open {c1_open:.2f})", meta
            return True, "PASSED_HA1_BULLISH", meta
        elif dir_upper == "SHORT":
            if c1_close >= c1_open:
                return False, f"HA1_REJECT_BEARISH (HA_Close {c1_close:.2f} >= HA_Open {c1_open:.2f})", meta
            return True, "PASSED_HA1_BEARISH", meta
        else:
            return False, f"INVALID_DIRECTION ({direction})", meta

    elif var_upper == "HA-2":
        prev_ha = df_ha.iloc[-2]
        for col in ["ha_open", "ha_high", "ha_low", "ha_close"]:
            if col not in prev_ha or pd.isna(prev_ha[col]):
                return False, f"MISSING_HA_FIELD_PREV ({col})", {}

        c2_open = float(prev_ha["ha_open"])
        c2_close = float(prev_ha["ha_close"])
        meta.update({
            "c2_ha_open": c2_open,
            "c2_ha_close": c2_close,
        })

        if dir_upper == "LONG":
            c1_bull = c1_close > c1_open
            c2_bull = c2_close > c2_open
            if not (c1_bull and c2_bull):
                return False, f"HA2_REJECT_BULLISH (Bar1 Bull: {c1_bull}, Bar2 Bull: {c2_bull})", meta
            return True, "PASSED_HA2_BULLISH", meta

        elif dir_upper == "SHORT":
            c1_bear = c1_close < c1_open
            c2_bear = c2_close < c2_open
            if not (c1_bear and c2_bear):
                return False, f"HA2_REJECT_BEARISH (Bar1 Bear: {c1_bear}, Bar2 Bear: {c2_bear})", meta
            return True, "PASSED_HA2_BEARISH", meta
        else:
            return False, f"INVALID_DIRECTION ({direction})", meta

    return False, f"INVALID_HA_VARIANT ({variant})", meta


def evaluate_signal(
    df: pd.DataFrame,
    symbol: str,
    require_today: Optional[bool] = None,
    ha_mode: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Evaluates the latest completed 1-hour candle for LONG or SHORT cross signals."""
    if df.empty or len(df) < 5:
        return None

    df_ind = calculate_indicators(df)
    n = len(df_ind)
    if n < 3:
        return None

    if require_today is None:
        require_today = ENFORCE_SAME_DAY_ALERT

    # Safeguard: Prevent alerting stale setups from previous trading days upon morning startup
    if require_today:
        last_dt = df_ind.index[-1]
        try:
            candle_date = last_dt.date()
        except AttributeError:
            candle_date = pd.to_datetime(last_dt).date()

        now_date = datetime.now(IST).date()
        if candle_date != now_date:
            return None

    curr = df_ind.iloc[-1]
    prev = df_ind.iloc[-2]

    curr_time = str(df_ind.index[-1])
    curr_price = float(curr["close"])
    curr_ema9 = float(curr["ema9"])
    curr_ema26 = float(curr["ema26"])
    prev_ema9 = float(prev["ema9"])
    prev_ema26 = float(prev["ema26"])

    curr_macd = float(curr["macd"])
    curr_signal = float(curr["macd_signal"])
    prev_macd = float(prev["macd"])
    prev_signal = float(prev["macd_signal"])

    prior_rvol = float(curr.get("rvol_prior", 1.0))
    daily_close = float(curr.get("daily_close", curr_price))
    daily_ema50 = float(curr.get("daily_ema50", curr.get("daily_ema_50", 0.0)))
    dist_ema26 = float(curr.get("dist_ema26_pct", 0.0))

    # Crossover flags
    bull_ema_cross = (prev_ema9 <= prev_ema26) and (curr_ema9 > curr_ema26)
    bear_ema_cross = (prev_ema9 >= prev_ema26) and (curr_ema9 < curr_ema26)

    bull_macd_cross = (prev_macd <= prev_signal) and (curr_macd > curr_signal)
    bear_macd_cross = (prev_macd >= prev_signal) and (curr_macd < curr_signal)

    # Check retrospective history for crossovers (covers today's active session + window)
    lookback = min(max(CONFIRMATION_WINDOW_CANDLES + 2, 8), n)
    recent = df_ind.iloc[-lookback:]

    last_bull_ema = None
    last_bull_macd = None
    last_bear_ema = None
    last_bear_macd = None

    for i in range(1, len(recent)):
        r_prev = recent.iloc[i - 1]
        r_curr = recent.iloc[i]
        bar_time = str(recent.index[i])
        idx = n - len(recent) + i

        if (r_prev["ema9"] <= r_prev["ema26"]) and (r_curr["ema9"] > r_curr["ema26"]):
            last_bull_ema = {"idx": idx, "time": bar_time}
        if (r_prev["ema9"] >= r_prev["ema26"]) and (r_curr["ema9"] < r_curr["ema26"]):
            last_bear_ema = {"idx": idx, "time": bar_time}

        if (r_prev["macd"] <= r_prev["macd_signal"]) and (r_curr["macd"] > r_curr["macd_signal"]):
            last_bull_macd = {"idx": idx, "time": bar_time}
        if (r_prev["macd"] >= r_prev["macd_signal"]) and (r_curr["macd"] < r_curr["macd_signal"]):
            last_bear_macd = {"idx": idx, "time": bar_time}

    curr_idx = n - 1

    active_ha_mode = (ha_mode or os.getenv("HA_FILTER_MODE", "NONE")).upper().strip()
    df_ha = None
    if active_ha_mode in ["HA-1", "HA-2"]:
        df_ha = compute_heikin_ashi(df)

    # Evaluate LONG
    if last_bull_ema and last_bull_macd:
        sep = abs(last_bull_ema["idx"] - last_bull_macd["idx"])
        cross_idx = max(last_bull_ema["idx"], last_bull_macd["idx"])
        cross_bar = df_ind.iloc[cross_idx]
        cross_time = df_ind.index[cross_idx]
        cross_time_dt = pd.to_datetime(cross_time)
        cross_atr = float(cross_bar.get("atr14", 0.0))

        # Freshness: crossover happened on current candle OR earlier in today's active session
        is_same_session = (cross_time_dt.date() == datetime.now(IST).date())
        is_fresh = (last_bull_ema["idx"] == curr_idx) or (last_bull_macd["idx"] == curr_idx) or is_same_session

        if require_today and not is_same_session:
            pass
        else:
            # Robust volume gate:
            # For morning 09:15 open, preceding bar is yesterday's 15:15 15-min stub.
            # Volume passes if current bar RVOL >= 0.80 OR prior full 1H bar >= 0.80 OR prior bar >= 0.80.
            c_rvol = float(cross_bar.get("rvol", 1.0))
            c_prior_rvol = float(cross_bar.get("rvol_prior", 1.0))
            is_morning = (cross_time_dt.hour == 9 and cross_time_dt.minute <= 30)
            if is_morning:
                prior_full_rvol = float(df_ind.iloc[cross_idx - 2].get("rvol", 1.0)) if cross_idx >= 2 else c_prior_rvol
                rvol_pass = (c_rvol >= MIN_PRIOR_RVOL) or (prior_full_rvol >= MIN_PRIOR_RVOL) or (c_prior_rvol >= MIN_PRIOR_RVOL)
                eff_rvol = max(c_rvol, prior_full_rvol)
            else:
                rvol_pass = (c_prior_rvol >= MIN_PRIOR_RVOL)
                eff_rvol = c_prior_rvol

            c_daily_close = float(cross_bar.get("daily_close", cross_bar["close"]))
            c_daily_ema50 = float(cross_bar.get("daily_ema50", cross_bar.get("daily_ema_50", 0.0)))
            regime_pass = (c_daily_close > c_daily_ema50) if c_daily_ema50 > 0 else True

            if sep <= CONFIRMATION_WINDOW_CANDLES and is_fresh and rvol_pass and regime_pass:
                candle_pass, candle_reason, candle_meta = evaluate_candle_and_wick_filter(cross_bar, cross_atr, "LONG")
                if not candle_pass:
                    logger.info(f"🚫 [CANDLE FILTER] LONG signal rejected for {symbol} at {cross_time}: {candle_reason}")
                else:
                    ha_pass = True
                    ha_reason = ""
                    ha_meta = {}
                    if active_ha_mode in ["HA-1", "HA-2"] and df_ha is not None:
                        ha_pass, ha_reason, ha_meta = evaluate_heikin_ashi_filter(df_ha.iloc[:cross_idx+1], direction="LONG", variant=active_ha_mode)

                    if not ha_pass:
                        logger.info(f"🚫 [HA FILTER] LONG signal rejected for {symbol} at {cross_time}: {ha_reason}")
                    else:
                        return {
                            "symbol": symbol,
                            "candle_time": str(cross_time),
                            "direction": "LONG",
                            "current_price": float(cross_bar["close"]),
                            "ema9": float(cross_bar["ema9"]),
                            "ema26": float(cross_bar["ema26"]),
                            "ema_cross_time": last_bull_ema["time"],
                            "macd": float(cross_bar["macd"]),
                            "macd_signal": float(cross_bar["macd_signal"]),
                            "macd_cross_time": last_bull_macd["time"],
                            "prior_rvol": eff_rvol,
                            "daily_close": c_daily_close,
                            "daily_ema50": c_daily_ema50,
                            "dist_ema26_pct": float(cross_bar.get("dist_ema26_pct", 0.0)),
                            "crossover_separation": sep,
                            "clv": candle_meta.get("clv"),
                            "candle_range": candle_meta.get("candle_range"),
                            "rejection_wick_ratio": candle_meta.get("rejection_wick_ratio"),
                            "atr14": cross_atr,
                            "ha_mode": active_ha_mode,
                            "ha_meta": ha_meta,
                        }

    # Evaluate SHORT
    if last_bear_ema and last_bear_macd:
        sep = abs(last_bear_ema["idx"] - last_bear_macd["idx"])
        cross_idx = max(last_bear_ema["idx"], last_bear_macd["idx"])
        cross_bar = df_ind.iloc[cross_idx]
        cross_time = df_ind.index[cross_idx]
        cross_time_dt = pd.to_datetime(cross_time)
        cross_atr = float(cross_bar.get("atr14", 0.0))

        is_same_session = (cross_time_dt.date() == datetime.now(IST).date())
        is_fresh = (last_bear_ema["idx"] == curr_idx) or (last_bear_macd["idx"] == curr_idx) or is_same_session

        if require_today and not is_same_session:
            pass
        else:
            c_rvol = float(cross_bar.get("rvol", 1.0))
            c_prior_rvol = float(cross_bar.get("rvol_prior", 1.0))
            is_morning = (cross_time_dt.hour == 9 and cross_time_dt.minute <= 30)
            if is_morning:
                prior_full_rvol = float(df_ind.iloc[cross_idx - 2].get("rvol", 1.0)) if cross_idx >= 2 else c_prior_rvol
                rvol_pass = (c_rvol >= MIN_PRIOR_RVOL) or (prior_full_rvol >= MIN_PRIOR_RVOL) or (c_prior_rvol >= MIN_PRIOR_RVOL)
                eff_rvol = max(c_rvol, prior_full_rvol)
            else:
                rvol_pass = (c_prior_rvol >= MIN_PRIOR_RVOL)
                eff_rvol = c_prior_rvol

            c_daily_close = float(cross_bar.get("daily_close", cross_bar["close"]))
            c_daily_ema50 = float(cross_bar.get("daily_ema50", cross_bar.get("daily_ema_50", 0.0)))
            regime_pass = (c_daily_close < c_daily_ema50) if c_daily_ema50 > 0 else True

            if sep <= CONFIRMATION_WINDOW_CANDLES and is_fresh and rvol_pass and regime_pass:
                candle_pass, candle_reason, candle_meta = evaluate_candle_and_wick_filter(cross_bar, cross_atr, "SHORT")
                if not candle_pass:
                    logger.info(f"🚫 [CANDLE FILTER] SHORT signal rejected for {symbol} at {cross_time}: {candle_reason}")
                else:
                    ha_pass = True
                    ha_reason = ""
                    ha_meta = {}
                    if active_ha_mode in ["HA-1", "HA-2"] and df_ha is not None:
                        ha_pass, ha_reason, ha_meta = evaluate_heikin_ashi_filter(df_ha.iloc[:cross_idx+1], direction="SHORT", variant=active_ha_mode)

                    if not ha_pass:
                        logger.info(f"🚫 [HA FILTER] SHORT signal rejected for {symbol} at {cross_time}: {ha_reason}")
                    else:
                        return {
                            "symbol": symbol,
                            "candle_time": str(cross_time),
                            "direction": "SHORT",
                            "current_price": float(cross_bar["close"]),
                            "ema9": float(cross_bar["ema9"]),
                            "ema26": float(cross_bar["ema26"]),
                            "ema_cross_time": last_bear_ema["time"],
                            "macd": float(cross_bar["macd"]),
                            "macd_signal": float(cross_bar["macd_signal"]),
                            "macd_cross_time": last_bear_macd["time"],
                            "prior_rvol": eff_rvol,
                            "daily_close": c_daily_close,
                            "daily_ema50": c_daily_ema50,
                            "dist_ema26_pct": float(cross_bar.get("dist_ema26_pct", 0.0)),
                            "crossover_separation": sep,
                            "clv": candle_meta.get("clv"),
                            "candle_range": candle_meta.get("candle_range"),
                            "rejection_wick_ratio": candle_meta.get("rejection_wick_ratio"),
                            "atr14": cross_atr,
                            "ha_mode": active_ha_mode,
                            "ha_meta": ha_meta,
                        }

    return None


# ==============================================================================
# STATE & DUPLICATE PREVENTION
# ==============================================================================
class StateManager:
    """Stores alert history and watchdog heartbeat safely across restarts."""

    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.state_dir / "nfo_9_26_ema_cross_state.json"
        self.heartbeat_file = self.state_dir / "nfo_9_26_ema_cross_heartbeat.json"

    def load_state(self) -> Dict[str, Any]:
        if self.state_file.exists():
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Error loading state from {self.state_file}: {e}")
        return {
            "version": "1.0",
            "active_symbols": 0,
            "last_scan_timestamp": None,
            "alerted_signals": [],
            "last_alert_time": None,
        }

    def save_state(self, state: Dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".json.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            os.replace(tmp, self.state_file)
        except Exception as e:
            logger.error(f"Failed to save state: {e}")
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass

    def update_heartbeat(self, status: str, scanned: int, signals: int, err: Optional[str] = None) -> None:
        now_dt = datetime.now(IST)
        now_ist = now_dt.strftime("%Y-%m-%d %H:%M:%S IST")
        data = {
            "strategy": STRATEGY_ID,
            "pid": os.getpid(),
            "timestamp": now_ist,
            "timestamp_epoch": now_dt.timestamp(),
            "status": status,
            "mode": "SCANNER_ONLY",
            "active_symbols_scanned": scanned,
            "signals_detected_total": signals,
            "error_message": err,
        }
        tmp = self.heartbeat_file.with_suffix(".json.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.heartbeat_file)
        except Exception as e:
            logger.error(f"Failed to save heartbeat: {e}")
            if tmp.exists():
                try:
                    tmp.unlink()
                except Exception:
                    pass


# ==============================================================================
# DATA FETCHER (OPENALGO REST API + LOCAL PARQUET FALLBACK)
# ==============================================================================
class DataFetcher:
    """Fetches completed 1-Hour candle history from OpenAlgo REST endpoint."""

    def __init__(self, host: str, api_key: str):
        self.host = host
        self.api_key = api_key
        self.session = requests.Session()

    def get_hourly_data(self, symbol: str) -> pd.DataFrame:
        """Fetches 1H OHLCV dataframe from OpenAlgo REST API."""
        now = datetime.now(IST)
        start_date = (now - timedelta(days=35)).strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        url = f"{self.host}/api/v1/history"
        payload = {
            "apikey": self.api_key,
            "symbol": symbol,
            "exchange": "NSE",
            "interval": "1h",
            "start_date": start_date,
            "end_date": end_date,
        }

        try:
            resp = self.session.post(url, json=payload, timeout=8)
            if resp.status_code == 200:
                raw = resp.json().get("data", [])
                if raw:
                    df = pd.DataFrame(raw)
                    if "timestamp" in df.columns:
                        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
                        df = df.set_index("datetime")
                    # Filter out currently forming incomplete bar
                    return self._filter_completed_candles(df, now)
        except Exception as e:
            logger.debug(f"OpenAlgo API fetch error for {symbol}: {e}")

        # Local fallback if parquets exist
        local_p = Path(f"/opt/9_26_ema_cross/data/{symbol}_1h.parquet")
        if local_p.exists():
            try:
                df = pd.read_parquet(local_p)
                return self._filter_completed_candles(df, now)
            except Exception:
                pass

        return pd.DataFrame()

    @staticmethod
    def _filter_completed_candles(df: pd.DataFrame, now_ist: datetime) -> pd.DataFrame:
        """Excludes the incomplete candle currently forming."""
        if df.empty:
            return df
        last_idx = df.index[-1]
        last_dt = last_idx.to_pydatetime() if isinstance(last_idx, pd.Timestamp) else pd.to_datetime(last_idx).to_pydatetime()
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=IST)
        else:
            last_dt = last_dt.astimezone(IST)

        # 15:15 candle completes at 15:30 (15 min), other 1H candles complete in 60 min
        duration = timedelta(minutes=15) if (last_dt.hour == 15 and last_dt.minute >= 15) else timedelta(hours=1)
        if now_ist < (last_dt + duration):
            return df.iloc[:-1].copy()
        return df.copy()


# ==============================================================================
# MAIN SCANNER RUNTIME LOOP
# ==============================================================================
def run_scanner():
    """Main execution entry point when started from OpenAlgo web UI."""
    global _RUNNING

    host, api_key, bot_token, chat_id = resolve_credentials()
    logger.info("=" * 70)
    logger.info(f"STARTING {STRATEGY_NAME} (PID {os.getpid()})")
    logger.info(f"OpenAlgo Host        : {host}")
    logger.info(f"Target Universe      : {len(NFO_UNIVERSE)} NFO Equities")
    logger.info(f"Timeframe            : 1-Hour Completed Candles")
    logger.info(f"Alert Delivery       : Telegram Bot ({chat_id})")
    logger.info(f"Safety Mode          : STRICT SCANNER_ONLY (Zero Live/Broker Execution)")
    logger.info("=" * 70)

    # State directory in /opt/openalgo/strategies/data or current dir
    state_dir = Path("/opt/openalgo/strategies/data")
    if not state_dir.exists():
        state_dir = Path(__file__).resolve().parent

    state_mgr = StateManager(state_dir)
    state = state_mgr.load_state()
    alerted_set = set(state.get("alerted_signals", []))

    data_fetcher = DataFetcher(host, api_key)
    notifier = TelegramNotifier(bot_token, chat_id)

    # Send one startup message to Telegram confirming the strategy is active
    startup_msg = (
        f"🟢 <b>Strategy Started: {STRATEGY_NAME}</b>\n\n"
        f"<b>Universe:</b> 206 NFO Stock Futures\n"
        f"<b>Timeframe:</b> 1-Hour Completed Bar\n"
        f"<b>Directions:</b> Dual (LONG &amp; SHORT)\n"
        f"<b>Filters:</b> RVOL ≥ 0.80 | Daily EMA 50 Regime\n"
        f"<b>Execution Mode:</b> 🛡️ SCANNER_ONLY (Alerts Only)\n"
        f"<b>Status:</b> Active and monitoring via OpenAlgo Dashboard."
    )
    notifier.send_message(startup_msg)

    total_signals = len(alerted_set)

    while _RUNNING:
        scan_start = time.time()
        scanned_count = 0
        new_alerts = 0

        logger.info(f"Starting 1H scan cycle across {len(NFO_UNIVERSE)} NFO instruments...")

        for sym in NFO_UNIVERSE:
            if not _RUNNING:
                break

            try:
                df = data_fetcher.get_hourly_data(sym)
                if df is not None and not df.empty:
                    scanned_count += 1
                    sig = evaluate_signal(df, sym)
                    if sig:
                        # Construct unique signal ID for deduplication
                        sig_id = f"{sym}_{sig['direction']}_{sig['candle_time']}"
                        if sig_id not in alerted_set:
                            logger.info(f"🚨 SIGNAL DETECTED: {sig['direction']} on {sym} @ ₹{sig['current_price']:,.2f} ({sig['candle_time']})")
                            sent = notifier.send_signal_alert(sig)
                            if sent:
                                alerted_set.add(sig_id)
                                new_alerts += 1
                                total_signals += 1
                                state["alerted_signals"] = list(alerted_set)[-1000:]
                                state["last_alert_time"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
                                state_mgr.save_state(state)
            except Exception as e:
                logger.debug(f"Error scanning {sym}: {e}")

            # Throttle (0.25s) to avoid API burst contention against 127.0.0.1:5000 / Fyers
            time.sleep(0.25)

        elapsed = time.time() - scan_start
        logger.info(f"Completed scan cycle: {scanned_count}/{len(NFO_UNIVERSE)} symbols in {elapsed:.1f}s. New alerts: {new_alerts}.")

        state["active_symbols"] = scanned_count
        state["last_scan_timestamp"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        state_mgr.save_state(state)
        state_mgr.update_heartbeat("RUNNING", scanned_count, total_signals)

        # Sleep interval (60 seconds) between scans, checking _RUNNING every second
        for _ in range(60):
            if not _RUNNING:
                break
            time.sleep(1)

    # Graceful shutdown finalization
    logger.info("Shutting down scanner...")
    state_mgr.update_heartbeat("STOPPED", 0, total_signals)
    shutdown_msg = (
        f"🔴 <b>Strategy Stopped: {STRATEGY_NAME}</b>\n\n"
        f"The strategy process was stopped via OpenAlgo Dashboard (vikashiname.in).\n"
        f"State saved cleanly. Monitoring paused."
    )
    notifier.send_message(shutdown_msg)
    logger.info("Graceful shutdown complete.")


if __name__ == "__main__":
    run_scanner()
