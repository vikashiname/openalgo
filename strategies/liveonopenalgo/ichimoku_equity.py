"""
================================================================================
OPENALGO LIVE STRATEGY: NFO TRADITIONAL ICHIMOKU VARIANT C (FROZEN V4 ENGINE)
================================================================================
File Role            : LIVE_OPENALGO_STRATEGY
Strategy Identifier  : ICHIMOKU_EQUITY_VARIANT_C
Target Universe      : Curated Golden 8 Champions (ADANIENT, BAJAJ-AUTO, NTPC,
                       MARUTI, JINDALSTEL, HCLTECH, SBIN, BAJFINANCE)
Exchange             : NFO (National Stock Exchange Futures & Options)
Default Product      : NRML (Normal Futures)
Timeframe            : 1-Hour (1H) Primary Execution with Daily MTF Confluence
Current Version      : 2.0.0-PROD (Certified Frozen V4 Variant C Baseline)
Validation Status    : Forensic V4 Validated (+₹506k Replication / +₹195k Conservative)
================================================================================
Strategy Architecture (Frozen V4 Variant C):
  1. Primary Signal Engine (1H Model I5 - Hosoda San Yaku Kouten):
     - San Yaku Kouten (Long):
       * 1H Completed Close > Cloud Top (Span A & Span B)
       * Tenkan-sen > Kijun-sen (TK Bullish or Bullish Cross)
       * Chikou Span > Past Close (Close[t] > Close[t-26])
       * Daily Close > Daily Cloud Top (Higher Timeframe Macro Confluence)
       * Relative Volume Gate: RVOL >= 0.80 (20-period SMA)
     - Long Only on Equities (Protects against asymmetric short gamma & decay).
     - Signal evaluation strictly on COMPLETED 1H candles (lookahead-free).
     - Execution at Next-Bar Open timing (09:17, 10:15:02, 11:15:02, etc.).

  2. Frozen Variant C Exit Architecture:
     - Initial Stop Loss: 2.0x ATR14 Adaptive Stop placed at entry.
     - Target 1 (+1.75R / 3.5x ATR14):
       * RETAIN ENTIRE ONE-EXCHANGE-LOT POSITION AT TARGET 1 (0% sold, 100% retained).
       * DO NOT ratchet stop loss to break-even at Target 1 (Organic trailing).
       * Marks Target 1 achieved and activates dynamic Kijun trailing runner.
     - Dynamic 1H Kijun Trailing:
       * Stop loss ratchets upward along 1H Kijun-sen floor (kijun * 0.998).
       * Exits full position when price breaches trailing Kijun floor or stop loss.
     - Structural Reversal Exit (Before Target 1):
       * Exits full position if Close < Cloud Bottom OR Tenkan < Kijun.
     - Position Sizing: Exactly ONE verified exchange lot. Zero pyramiding/averaging.

  3. Mandatory Production Safety & Risk Controls:
     - Broker order-status polling & verification via /api/v1/orderstatus.
     - Full positionbook reconciliation against /api/v1/positionbook.
     - Completed candle filtering (strictly excludes forming in-progress bars).
     - Duplicate order prevention via candle timestamp deduplication.
     - Zero research CSV fallback (fail-closed if broker history unavailable).
     - Stale data rejection (rejects feeds > 75 minutes old during market hours).
     - Daily Loss Limit circuit breaker (halts fresh trading if breach occurs).
     - Emergency file-based kill switch (KILL_SWITCH / EMERGENCY_STOP).
     - Single-instance process lock via fcntl (/tmp/ichimoku_equity.lock).
     - Zero hardcoded credentials (strictly sourced from environment/.env).
================================================================================
"""

import argparse
import fcntl
import json
import logging
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime, timedelta, timezone, time as dt_time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

# Add project root to sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Single-instance file lock
_LOCK_FILE = None


def acquire_single_instance_lock(lock_name: str = "ichimoku_equity") -> bool:
    global _LOCK_FILE
    lock_path = f"/tmp/{lock_name}.lock"
    try:
        _LOCK_FILE = open(lock_path, "w")
        fcntl.flock(_LOCK_FILE, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _LOCK_FILE.write(f"{os.getpid()}\n")
        _LOCK_FILE.flush()
        return True
    except (BlockingIOError, IOError):
        logger.error(
            f"🛑 [LOCK REJECTED] Another instance of {lock_name} is already active on this system (lockfile: {lock_path}). Exiting."
        )
        sys.exit(1)


# Load environment variables cleanly without hardcoded fallbacks
try:
    from dotenv import load_dotenv, find_dotenv
    load_dotenv(find_dotenv(), override=False)
except ImportError:
    pass

for candidate in [
    ROOT_DIR / ".env",
    Path.cwd() / ".env",
    Path("/opt/openalgo/.env"),
    SCRIPT_DIR.parent / ".env",
    SCRIPT_DIR / ".env",
]:
    if candidate.exists():
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip("'\"")
                        if k and k not in os.environ:
                            os.environ[k] = v
            break
        except Exception:
            pass

# ==============================================================================
# 1. FILE PATHS & SYSTEM CONSTANTS
# ==============================================================================
LOG_FILE_PATH = Path(os.getenv("LOG_FILE", SCRIPT_DIR / "ichimoku_equity.log"))
STATE_FILE_PATH = Path(os.getenv("STATE_FILE", SCRIPT_DIR / "ichimoku_equity_state.json"))
HEARTBEAT_FILE_PATH = Path(os.getenv("HEARTBEAT_FILE", SCRIPT_DIR / "ichimoku_equity_heartbeat.json"))
KILL_SWITCH_FILE_PATH = Path(os.getenv("KILL_SWITCH_FILE", SCRIPT_DIR / "KILL_SWITCH"))

STRATEGY_NAME = os.getenv("STRATEGY_NAME", "ICHIMOKU_EQUITY_VARIANT_C")
EXCHANGE = os.getenv("EXCHANGE", "NFO")
PRODUCT = os.getenv("PRODUCT", "NRML")
INTERVAL = os.getenv("INTERVAL", "1h")
TICK_SIZE = 0.05

# The 8 Golden Champions Universe
GOLDEN_CHAMPIONS = [
    "ADANIENT", "BAJAJ-AUTO", "NTPC", "MARUTI",
    "JINDALSTEL", "HCLTECH", "SBIN", "BAJFINANCE"
]

SECTOR_MAP = {
    "ADANIENT": "CONGLOMERATE",
    "BAJAJ-AUTO": "AUTO",
    "MARUTI": "AUTO",
    "NTPC": "POWER",
    "JINDALSTEL": "METALS",
    "HCLTECH": "IT",
    "SBIN": "BANKING",
    "BAJFINANCE": "FINANCE"
}

ALLOWED_FUTURES_TYPES = {"FUT", "FUTSTK"}
MANUAL_EXIT_CLASSIFICATION = "MANUAL_OR_EXTERNAL_EXIT"
STRATEGY_EXIT_CLASSIFICATION = "STRATEGY_EXIT"
MIN_HISTORY_CALENDAR_DAYS = int(os.getenv("MIN_HISTORY_CALENDAR_DAYS", "160"))
DEFAULT_HISTORY_LIMIT = int(os.getenv("DEFAULT_HISTORY_LIMIT", "700"))

# Strategy Parameters (V4 Frozen Variant C)
TENKAN_PERIOD = int(os.getenv("TENKAN_PERIOD", "9"))
KIJUN_PERIOD = int(os.getenv("KIJUN_PERIOD", "26"))
SENKOU_B_PERIOD = int(os.getenv("SENKOU_B_PERIOD", "52"))
DISPLACEMENT = int(os.getenv("DISPLACEMENT", "26"))
ATR_PERIOD = int(os.getenv("ATR_PERIOD", "14"))

STOP_LOSS_ATR_MULT = float(os.getenv("STOP_LOSS_ATR_MULT", "2.0"))     # 2.0x ATR14
PROFIT_TARGET_ATR_MULT = float(os.getenv("PROFIT_TARGET_ATR_MULT", "3.5")) # 3.5x ATR14 = 1.75R
MIN_RVOL = float(os.getenv("MIN_RVOL", "0.80"))

# Risk Controls
LOTS = int(os.getenv("LOTS", "1"))                                     # Strictly 1 exchange lot
MAX_ACTIVE_POSITIONS = int(os.getenv("MAX_ACTIVE_POSITIONS", "1"))     # Initial controlled live rollout = 1 position
MAX_PER_SECTOR = int(os.getenv("MAX_PER_SECTOR", "1"))                 # Max 1 trade per sector
DAILY_LOSS_LIMIT = float(os.getenv("DAILY_LOSS_LIMIT", "25000.0"))     # Max cumulative daily loss limit (₹)
ORDER_PACING_DELAY_SEC = float(os.getenv("ORDER_PACING_DELAY_SEC", "0.25"))
MAX_ORDER_POLL_SEC = int(os.getenv("MAX_ORDER_POLL_SEC", "25"))
STALE_DATA_TIMEOUT_SEC = int(os.getenv("STALE_DATA_TIMEOUT_SEC", "4500")) # 75 mins

# IST Timezone (+05:30)
IST = timezone(timedelta(hours=5, minutes=30))

# ==============================================================================
# 2. LOGGING SETUP
# ==============================================================================
logger = logging.getLogger("ICHIMOKU_EQUITY")
logger.setLevel(logging.INFO)
if not logger.handlers:
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    try:
        LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            LOG_FILE_PATH, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except Exception as e:
        print(f"Warning: Failed to setup RotatingFileHandler for {LOG_FILE_PATH}: {e}", file=sys.stderr)

# ==============================================================================
# 3. OPENALGO & TELEGRAM CONFIGURATION (ZERO HARDCODED SECRETS)
# ==============================================================================
OPENALGO_HOST = os.getenv("OPENALGO_HOST", "http://127.0.0.1:5000")
if not OPENALGO_HOST.startswith("http"):
    OPENALGO_HOST = f"http://{OPENALGO_HOST}"

OPENALGO_API_KEY = os.getenv("OPENALGO_API_KEY") or os.getenv("API_KEY") or ""
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")


def round_to_tick(price: float, tick: float = TICK_SIZE) -> float:
    """Rounds price to the nearest exchange tick grid."""
    if tick <= 0:
        return round(price, 2)
    return round(round(price / tick) * tick, 2)


def send_telegram_alert(message: str) -> bool:
    clean_msg = message.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", "")
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.info(f"📢 [TELEGRAM - CONSOLE DISPATCH]\n{clean_msg}")
        return True

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=8)
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"Telegram dispatch failed: {e}")
        return False


# ==============================================================================
# 4. TIME & SESSION HELPERS
# ==============================================================================
def get_current_ist() -> datetime:
    return datetime.now(timezone.utc).astimezone(IST)


def is_nfo_trading_time(now_dt: Optional[datetime] = None) -> Tuple[bool, str]:
    now = now_dt or get_current_ist()
    if now.weekday() >= 5:
        return False, "WEEKEND_CLOSED"
    m = now.hour * 60 + now.minute
    # NSE market hours: 09:15 to 15:30 IST
    if 9 * 60 + 15 <= m <= 15 * 60 + 30:
        return True, "SESSION_ACTIVE"
    return False, "HOURS_CLOSED"


def calculate_market_trading_seconds_elapsed(last_candle_time: datetime, now_ist: datetime) -> float:
    """
    Computes elapsed active NSE trading seconds between last_candle_time and now_ist.
    Accounts for overnight sessions, weekends, and non-trading hours so that valid
    completed candles from the prior trading session are not erroneously flagged as stale.
    """
    if last_candle_time.tzinfo is None:
        last_candle_time = last_candle_time.replace(tzinfo=IST)
    else:
        last_candle_time = last_candle_time.astimezone(IST)

    if now_ist.tzinfo is None:
        now_ist = now_ist.replace(tzinfo=IST)
    else:
        now_ist = now_ist.astimezone(IST)

    if now_ist <= last_candle_time:
        return 0.0

    # Determine end time of the completed candle:
    # 15:15 candle runs 15 mins to 15:30; standard 1H candles run 60 mins.
    if last_candle_time.hour == 15 and last_candle_time.minute >= 15:
        candle_end = datetime.combine(last_candle_time.date(), dt_time(15, 30), tzinfo=IST)
    else:
        candle_end = last_candle_time + timedelta(hours=1)

    if now_ist <= candle_end:
        return 0.0

    # Same day case: both candle and now_ist are on the same day
    if last_candle_time.date() == now_ist.date():
        return (now_ist - candle_end).total_seconds()

    # Different day case (overnight or weekend):
    # 1. Trading seconds remaining on the candle day after candle_end (up to 15:30)
    market_close_candle_day = datetime.combine(last_candle_time.date(), dt_time(15, 30), tzinfo=IST)
    sec_candle_day = max(0.0, (market_close_candle_day - candle_end).total_seconds())

    # 2. Intervening full trading days (Monday to Friday, excluding weekend days)
    sec_intervening = 0.0
    cur_date = last_candle_time.date() + timedelta(days=1)
    while cur_date < now_ist.date():
        if cur_date.weekday() < 5:  # Monday to Friday
            sec_intervening += 6.25 * 3600  # 6h 15m = 22,500 seconds
        cur_date += timedelta(days=1)

    # 3. Trading seconds elapsed today (from 09:15 up to now_ist, clamped to 15:30)
    market_open_today = datetime.combine(now_ist.date(), dt_time(9, 15), tzinfo=IST)
    market_close_today = datetime.combine(now_ist.date(), dt_time(15, 30), tzinfo=IST)

    if now_ist < market_open_today:
        sec_today = 0.0
    else:
        clamped_now = min(now_ist, market_close_today)
        sec_today = max(0.0, (clamped_now - market_open_today).total_seconds())

    return sec_candle_day + sec_intervening + sec_today


def is_entry_allowed_time(now_dt: Optional[datetime] = None) -> bool:
    """Blocks fresh entries after 14:30 PM IST to prevent late-day overnight trap."""
    now = now_dt or get_current_ist()
    m = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= m <= (14 * 60 + 30)


def is_within_expiry_blackout(dt: datetime) -> Tuple[bool, str]:
    """
    Checks if datetime is within 48 hours of monthly expiry (last Thursday).
    Matches V4 research engine rule.
    """
    year = dt.year
    month = dt.month
    import calendar
    last_day = calendar.monthrange(year, month)[1]
    last_date = datetime(year, month, last_day, tzinfo=IST)
    offset = (last_date.weekday() - 3) % 7
    last_thursday = last_date - timedelta(days=offset)
    expiry_end = datetime.combine(last_thursday.date(), dt_time(15, 30), tzinfo=IST)
    blackout_start = expiry_end - timedelta(hours=48)

    if blackout_start <= dt <= expiry_end:
        return True, f"EXPIRY_BLACKOUT (Expiry: {last_thursday.strftime('%Y-%m-%d')})"
    return False, "NORMAL"


def get_seconds_to_next_candle_boundary(now_dt: Optional[datetime] = None, buffer_seconds: int = 2) -> float:
    """
    Computes exact seconds until the next scan boundary:
      09:17:02 (Morning Market Settling Scan)
      10:15:02, 11:15:02, 12:15:02, 13:15:02, 14:15:02, 15:15:02, 15:30:02
    """
    now = now_dt or get_current_ist()
    today = now.date()

    if now.weekday() >= 5:
        days_ahead = 7 - now.weekday()
        target_date = today + timedelta(days=days_ahead)
        target_dt = datetime.combine(target_date, dt_time(9, 17, buffer_seconds), tzinfo=IST)
        return max(5.0, (target_dt - now).total_seconds())

    boundary_times = [
        (9, 17, buffer_seconds),
        (10, 15, buffer_seconds),
        (11, 15, buffer_seconds),
        (12, 15, buffer_seconds),
        (13, 15, buffer_seconds),
        (14, 15, buffer_seconds),
        (15, 15, buffer_seconds),
        (15, 30, buffer_seconds)
    ]
    for h, m, s in boundary_times:
        b_dt = datetime.combine(today, dt_time(h, m, s), tzinfo=IST)
        diff = (b_dt - now).total_seconds()
        if diff > 0.5:
            return diff

    # After market close, sleep until next morning 09:17
    next_day = today + timedelta(days=1)
    while next_day.weekday() >= 5:
        next_day += timedelta(days=1)
    next_b = datetime.combine(next_day, dt_time(9, 17, buffer_seconds), tzinfo=IST)
    return max(5.0, (next_b - now).total_seconds())


# ==============================================================================
# 5. MATHEMATICAL & INDICATOR ENGINES (LOOKAHEAD-FREE)
# ==============================================================================
def compute_ichimoku_and_atr(df: pd.DataFrame) -> pd.DataFrame:
    """Calculates 1H Ichimoku, ATR14, RVOL, and Daily Cloud Confluence lookahead-free."""
    data = df.copy()
    data.columns = [c.lower() for c in data.columns]
    high = data["high"]
    low = data["low"]
    close = data["close"]
    vol = data["volume"].replace(0, np.nan) if "volume" in data.columns else pd.Series(1.0, index=data.index)

    # 1. 1H Ichimoku Lines
    data["tenkan"] = (high.rolling(TENKAN_PERIOD, min_periods=5).max() + low.rolling(TENKAN_PERIOD, min_periods=5).min()) / 2.0
    data["kijun"] = (high.rolling(KIJUN_PERIOD, min_periods=10).max() + low.rolling(KIJUN_PERIOD, min_periods=10).min()) / 2.0

    raw_span_a = (data["tenkan"] + data["kijun"]) / 2.0
    raw_span_b = (high.rolling(SENKOU_B_PERIOD, min_periods=20).max() + low.rolling(SENKOU_B_PERIOD, min_periods=20).min()) / 2.0

    data["senkou_a"] = raw_span_a.shift(DISPLACEMENT)
    data["senkou_b"] = raw_span_b.shift(DISPLACEMENT)
    data["cloud_top"] = np.maximum(data["senkou_a"], data["senkou_b"])
    data["cloud_bottom"] = np.minimum(data["senkou_a"], data["senkou_b"])
    data["chikou_past_close"] = close.shift(DISPLACEMENT)

    # 2. ATR 14
    prev_close = close.shift(1)
    tr = np.maximum(high - low, np.maximum((high - prev_close).abs(), (low - prev_close).abs()))
    data["atr14"] = tr.rolling(ATR_PERIOD, min_periods=5).mean().bfill()

    # 3. RVOL (Prior 20-period SMA, lookahead-free; fail closed if volume missing)
    if "volume" in data.columns:
        vol_sma20 = vol.shift(1).rolling(20, min_periods=10).mean()
        data["rvol"] = np.where((vol_sma20 > 0) & pd.notna(vol), vol / vol_sma20, np.nan)
    else:
        data["rvol"] = np.nan

    # 4. Multi-Timeframe Daily Cloud (1D Resample shifted by 1 day)
    try:
        daily = data.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        d_tenkan = (daily["high"].rolling(9).max() + daily["low"].rolling(9).min()) / 2.0
        d_kijun = (daily["high"].rolling(26).max() + daily["low"].rolling(26).min()) / 2.0
        d_span_a = ((d_tenkan + d_kijun) / 2.0).shift(26)
        d_span_b = ((daily["high"].rolling(52).max() + daily["low"].rolling(52).min()) / 2.0).shift(26)
        daily["daily_cloud_top"] = np.maximum(d_span_a, d_span_b)

        daily_shifted = daily.shift(1)
        normalized_dates = pd.Series(data.index.normalize(), index=data.index)
        data["daily_cloud_top"] = normalized_dates.map(daily_shifted["daily_cloud_top"]).ffill()
    except Exception:
        data["daily_cloud_top"] = np.nan

    return data


def _to_ist_datetime(ts: Any) -> datetime:
    """Normalizes a Timestamp or datetime to timezone-aware IST datetime."""
    dt = ts.to_pydatetime() if isinstance(ts, pd.Timestamp) else pd.to_datetime(ts).to_pydatetime()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _candle_end_ist(candle_dt: datetime) -> datetime:
    """Returns the completion timestamp of a 1H NFO candle in IST."""
    candle_ist = _to_ist_datetime(candle_dt)
    duration = timedelta(minutes=15) if (candle_ist.hour == 15 and candle_ist.minute >= 15) else timedelta(hours=1)
    return candle_ist + duration


def filter_completed_candles(df: pd.DataFrame, now_ist: datetime) -> pd.DataFrame:
    """
    Excludes any incomplete or future candle currently forming.
    NSE 1H bar duration is 60 minutes, except 15:15-15:30 which is 15 minutes.
    """
    if df is None or df.empty:
        return df
    now_cmp = _to_ist_datetime(now_ist)
    completed_mask = [_candle_end_ist(idx) <= now_cmp for idx in df.index]
    return df.loc[completed_mask].copy()


def evaluate_candle_quality_and_recovery(
    df: pd.DataFrame, 
    cur_atr: float
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Evaluates candle quality, range sufficiency, close location (CLV), 
    and bearish pressure recovery for fresh long entries.
    
    Rules (Phase 2 & 3):
      A. Bullish Candle Requirement: cur_close > cur_open (Doji rejected)
      B. Close Location Value (CLV): CLV = (cur_close - cur_low) / (cur_high - cur_low) >= 0.40
      C. Minimum Candle Range: candle_range >= 0.25 * ATR14 (micro-candles rejected)
      D. Bearish Pressure Validation: If prior candle was bearish (prev_close < prev_open),
         require cur_high > prev_high OR cur_close > (prev_high + prev_low) / 2.0
      E. Consecutive Bearish Sequence Recovery: If preceding 2-3 candles were consecutively
         bearish, require meaningful recovery:
         (cur_close > prev_close AND cur_close > prev_midpoint AND clv >= 0.50)
         OR (cur_high > max(preceding bearish highs)).
         
    Returns:
      (passed: bool, reject_reason: str, metadata: dict)
    """
    if df is None or len(df) < 2:
        return False, "INSUFFICIENT_DATA (Need at least 2 completed bars)", {}

    if cur_atr is None or pd.isna(cur_atr) or cur_atr <= 0:
        return False, f"INVALID_ATR ({cur_atr})", {}

    last_bar = df.iloc[-1]
    prev_bar = df.iloc[-2]

    # Check OHLC fields present and valid
    for col in ["open", "high", "low", "close"]:
        if col not in last_bar or pd.isna(last_bar[col]):
            return False, f"MISSING_OHLC (last_bar missing '{col}')", {}
        if col not in prev_bar or pd.isna(prev_bar[col]):
            return False, f"MISSING_OHLC (prev_bar missing '{col}')", {}

    cur_open = float(last_bar["open"])
    cur_high = float(last_bar["high"])
    cur_low = float(last_bar["low"])
    cur_close = float(last_bar["close"])

    prev_open = float(prev_bar["open"])
    prev_high = float(prev_bar["high"])
    prev_low = float(prev_bar["low"])
    prev_close = float(prev_bar["close"])

    candle_range = cur_high - cur_low

    # Case 12: Zero-range candle check
    if candle_range <= 0.0:
        return False, f"ZERO_RANGE_CANDLE (High: {cur_high} == Low: {cur_low})", {}

    # Case 13: Data anomaly check
    if cur_close < cur_low or cur_close > cur_high or cur_open < cur_low or cur_open > cur_high:
        return False, "DATA_ANOMALY (Open/Close outside High-Low range)", {}

    # A. Bullish Candle Requirement: cur_close > cur_open (Doji rejected)
    if cur_close <= cur_open:
        return False, f"BEARISH_OR_DOJI_CANDLE (Close ₹{cur_close:,.2f} <= Open ₹{cur_open:,.2f})", {
            "cur_close": cur_close, "cur_open": cur_open
        }

    # B. Close Location Value (CLV)
    clv = (cur_close - cur_low) / candle_range
    if clv < 0.40:
        return False, f"WEAK_CLV ({clv:.3f} < 0.40 threshold, closed in lower 60% of bar)", {
            "clv": clv, "candle_range": candle_range
        }

    # C. Minimum Candle Range: candle_range >= 0.25 * ATR14
    min_required_range = 0.25 * cur_atr
    if candle_range < min_required_range:
        return False, f"MICRO_CANDLE_RANGE (Range ₹{candle_range:,.2f} < 0.25*ATR14 ₹{min_required_range:,.2f})", {
            "candle_range": candle_range, "min_required_range": min_required_range
        }

    # Count consecutive bearish candles ending at prev_bar (t-1, t-2, t-3)
    consec_red = 0
    consec_indices = []
    # Check up to 3 bars back from prev_bar: iloc[-2], iloc[-3], iloc[-4]
    for idx in range(-2, -min(len(df) + 1, 6), -1):
        bar_i = df.iloc[idx]
        b_open = float(bar_i["open"]) if "open" in bar_i and pd.notna(bar_i["open"]) else np.nan
        b_close = float(bar_i["close"]) if "close" in bar_i and pd.notna(bar_i["close"]) else np.nan
        if pd.notna(b_open) and pd.notna(b_close) and (b_close < b_open):
            consec_red += 1
            consec_indices.append(idx)
        else:
            break

    prev_midpoint = (prev_high + prev_low) / 2.0

    # E. Consecutive Bearish Candle Analysis (2 or more consecutive preceding red bars)
    if consec_red >= 2:
        preceding_highs = [float(df.iloc[i]["high"]) for i in consec_indices if "high" in df.iloc[i]]
        max_preceding_high = max(preceding_highs) if preceding_highs else prev_high
        
        broke_sequence_high = cur_high > max_preceding_high
        meaningful_rebound = (cur_close > prev_close) and (cur_close > prev_midpoint) and (clv >= 0.50)

        if not (broke_sequence_high or meaningful_rebound):
            return False, (
                f"WEAK_RECOVERY_FROM_CONSECUTIVE_BEARISH_PRESSURE ({consec_red} consecutive red bars; "
                f"CLV: {clv:.2f}, failed to break sequence high ₹{max_preceding_high:,.2f} or close above midpoint ₹{prev_midpoint:,.2f} with CLV >= 0.50)"
            ), {"consec_red": consec_red, "clv": clv}

    # D. Single Bearish Pressure Validation (when prev_bar is bearish)
    elif prev_close < prev_open:
        breaks_prev_high = cur_high > prev_high
        closes_above_prev_mid = cur_close > prev_midpoint

        if not (breaks_prev_high or closes_above_prev_mid):
            return False, (
                f"UNRESOLVED_BEARISH_PRESSURE (Prev candle was bearish; current bar failed to break high ₹{prev_high:,.2f} "
                f"or close above midpoint ₹{prev_midpoint:,.2f})"
            ), {
                "prev_high": prev_high, "prev_midpoint": prev_midpoint,
                "cur_high": cur_high, "cur_close": cur_close
            }

    metadata = {
        "cur_open": cur_open,
        "cur_close": cur_close,
        "cur_high": cur_high,
        "cur_low": cur_low,
        "candle_range": candle_range,
        "clv": clv,
        "cur_atr": cur_atr,
        "consec_red": consec_red,
    }
    return True, "PASSED_CANDLE_QUALITY", metadata


# ==============================================================================
# 6. PERSISTENT STATE MANAGER
# ==============================================================================
class PersistentStateManager:
    """Atomic, crash-safe state persistence for ichimoku_equity.py."""

    def __init__(self, file_path: Path):
        self.file_path = file_path
        self.state: Dict[str, Any] = self.load_state()

    def _default_state(self) -> Dict[str, Any]:
        now_ist = get_current_ist()
        return {
            "version": "2.1.0-PROD-VARIANT-C",
            "strategy": STRATEGY_NAME,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "positions": {},       # symbol -> position dict
            "pending_orders": {},  # order_id -> pending order metadata
            "reconciliation_ambiguous": False,
            "reconciliation_status": "NOT_RECONCILED",
            "last_reconciliation_time": None,
            "manual_exit_locks": {},     # symbol -> lock state dict
            "manual_exit_events": [],    # audit log of manual/external exit events
            "recent_strategy_exits": {}, # symbol -> last verified strategy exit record
            "external_contract_positions": {}, # contract -> external qty observed when flat
            "daily_pnl": 0.0,
            "daily_pnl_date": now_ist.strftime("%Y-%m-%d"),
            "trade_history": [],
            "last_scan_time": None,
            "last_processed_candles": {}
        }

    def _backup_corrupt_state(self):
        """Preserves unreadable/corrupt state file before fail-closed reset."""
        try:
            if self.file_path.exists():
                backup_path = self.file_path.with_suffix(f".corrupt_{int(time.time())}.json")
                shutil.copy2(self.file_path, backup_path)
                logger.critical(f"🛑 Backed up corrupt state file to {backup_path}")
        except Exception as be:
            logger.error(f"Failed to backup corrupt state file: {be}")

    def load_state(self) -> Dict[str, Any]:
        if not self.file_path.exists():
            logger.warning(
                f"⚠️ State file not found at {self.file_path}; initializing fresh empty state. "
                f"(If a live position may exist, reconciliation will check OpenAlgo attribution.)"
            )
            default = self._default_state()
            self.save_state(default)
            return default
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("positions"), dict):
                defaults = self._default_state()
                for key, val in defaults.items():
                    if key not in data or data[key] is None and isinstance(val, (dict, list, bool)):
                        data[key] = val
                today_str = get_current_ist().strftime("%Y-%m-%d")
                if data.get("daily_pnl_date") != today_str:
                    data["daily_pnl"] = 0.0
                    data["daily_pnl_date"] = today_str
                existing_strat = str(data.get("strategy") or "").strip()
                if existing_strat and existing_strat.upper() != STRATEGY_NAME.upper():
                    logger.warning(
                        f"⚠️ State file strategy '{existing_strat}' differs from active STRATEGY_NAME '{STRATEGY_NAME}'."
                    )
                logger.info(
                    f"ℹ️ Loaded state from {self.file_path} "
                    f"(tracked positions: {len(data['positions'])}, status: {data.get('reconciliation_status')})"
                )
                return data
            raise ValueError("Invalid state schema: missing 'positions' dict")
        except Exception as e:
            logger.critical(f"🛑 [CORRUPT STATE FAIL-CLOSED] Error loading state from {self.file_path}: {e}")
            self._backup_corrupt_state()
            fail_closed = self._default_state()
            fail_closed["reconciliation_ambiguous"] = True
            fail_closed["reconciliation_status"] = "STATE_CORRUPT"
            self.save_state(fail_closed)
            send_telegram_alert(
                f"🚨 <b>STATE FILE CORRUPT — FAIL CLOSED</b>\n"
                f"Strategy: <code>{STRATEGY_NAME}</code>\n"
                f"Fresh entries blocked until manual review."
            )
            return fail_closed

    def save_state(self, state: Optional[Dict[str, Any]] = None):
        if state is not None:
            self.state = state
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = self.file_path.with_suffix(".tmp")
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2, default=str)
            tmp_file.replace(self.file_path)
        except Exception as e:
            logger.error(f"Failed to persist state: {e}")


# ==============================================================================
# 7. MAIN ICHIMOKU EQUITY TRADING ENGINE (VARIANT C)
# ==============================================================================
class IchimokuEquityEngine:
    def __init__(
        self,
        symbols: Optional[List[str]] = None,
        lots: int = LOTS,
        max_active: int = MAX_ACTIVE_POSITIONS,
        host: str = OPENALGO_HOST,
        api_key: str = OPENALGO_API_KEY
    ):
        self.symbols = symbols or GOLDEN_CHAMPIONS
        self.lots = lots
        self.max_active = max_active
        self.host = host
        self.api_key = api_key
        self.state_mgr = PersistentStateManager(STATE_FILE_PATH)
        self.contract_cache: Dict[str, Dict[str, Any]] = {}
        self.session = requests.Session()
        self.last_candle_fetch_time: Dict[str, float] = {}
        self.candle_cache: Dict[str, pd.DataFrame] = {}
        self.is_running = True

        if not self.api_key:
            logger.error("🛑 [FATAL] OPENALGO_API_KEY is not configured! Halting startup.")
            raise RuntimeError("OPENALGO_API_KEY environment variable is missing. Halting startup.")

        logger.info("=" * 80)
        logger.info(f"🚀 INITIALIZING {STRATEGY_NAME} (FROZEN V4 VARIANT C ENGINE)")
        logger.info(f"  • Universe        : {', '.join(self.symbols)} ({len(self.symbols)} symbols)")
        logger.info(f"  • Host Server     : {self.host}")
        logger.info(f"  • State File      : {self.state_mgr.file_path}")
        logger.info(f"  • Exchange/Product: {EXCHANGE} / {PRODUCT}")
        logger.info(f"  • Stop Loss       : {STOP_LOSS_ATR_MULT}x ATR14 Adaptive Initial Stop")
        logger.info(f"  • Target 1 (1.75R): +{PROFIT_TARGET_ATR_MULT}x ATR14 (Retain 100% position, No BE snap)")
        logger.info(f"  • Dynamic Runner  : 1H Kijun-sen Trailing Floor (kijun * 0.998)")
        logger.info(f"  • Sizing & Caps   : {self.lots} Lot(s) | Max Active: {self.max_active} | Sector Cap: {MAX_PER_SECTOR}")
        logger.info(f"  • Daily Loss Limit: ₹{DAILY_LOSS_LIMIT:,.2f}")
        logger.info("=" * 80)

    def write_heartbeat(self, status: str = "ACTIVE", current_action: str = "IDLE"):
        data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "strategy": STRATEGY_NAME,
            "status": status,
            "current_action": current_action,
            "open_positions": len(self.state_mgr.state.get("positions", {})),
            "tracked_symbols": self.symbols,
            "last_scan": self.state_mgr.state.get("last_scan_time"),
            "daily_pnl": self.state_mgr.state.get("daily_pnl", 0.0)
        }
        try:
            tmp = HEARTBEAT_FILE_PATH.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            tmp.replace(HEARTBEAT_FILE_PATH)
        except Exception:
            pass

    def check_kill_switch(self) -> bool:
        """Checks if emergency kill switch file exists."""
        if KILL_SWITCH_FILE_PATH.exists():
            logger.critical(f"🛑 [EMERGENCY KILL SWITCH ACTIVATED] Found {KILL_SWITCH_FILE_PATH}!")
            send_telegram_alert(
                f"🚨 <b>EMERGENCY KILL SWITCH ACTIVATED</b>\n"
                f"Strategy: <code>{STRATEGY_NAME}</code>\n"
                f"Trigger: Kill switch file detected. Ceasing all execution."
            )
            return True
        return False

    def compute_total_daily_pnl(self) -> float:
        """Calculates cumulative daily PnL = Realized + Unrealized MTM - Estimated Friction."""
        realized = float(self.state_mgr.state.get("daily_pnl", 0.0))
        unrealized = 0.0
        positions = self.state_mgr.state.get("positions", {})
        for sym, pos in positions.items():
            entry_px = float(pos.get("entry_price", 0.0))
            last_ltp = float(pos.get("last_ltp", entry_px))
            qty = int(pos.get("remaining_qty", 0))
            unrealized += (last_ltp - entry_px) * qty

        trade_count = len(self.state_mgr.state.get("trade_history", []))
        est_friction = trade_count * 600.0
        return realized + unrealized - est_friction

    def check_daily_loss_limit(self) -> bool:
        """Returns True if cumulative daily loss (Realized + MTM - Friction) exceeds DAILY_LOSS_LIMIT."""
        total_pnl = self.compute_total_daily_pnl()
        if total_pnl <= -DAILY_LOSS_LIMIT:
            logger.error(
                f"🛑 [DAILY LOSS LIMIT BREACHED] Cumulative PnL (Realized + MTM - Friction): ₹{total_pnl:,.2f} <= -₹{DAILY_LOSS_LIMIT:,.2f}. Blocking fresh entries."
            )
            return True
        return False

    def check_openalgo_connection(self, max_retries: int = 6, retry_delay: float = 3.0) -> bool:
        url = f"{self.host.rstrip('/')}/api/v1/ping"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        for attempt in range(1, max_retries + 1):
            try:
                resp = self.session.post(url, json={"apikey": self.api_key}, headers=headers, timeout=10)
                if resp.status_code == 200:
                    logger.info(f"✅ OpenAlgo API online at {self.host}")
                    return True
            except Exception as e:
                logger.warning(f"⚠️ OpenAlgo reachability check attempt {attempt}/{max_retries} failed: {e}")
            if attempt < max_retries:
                time.sleep(retry_delay)
        return False

    @staticmethod
    def _is_paper_mode_required() -> bool:
        """Returns True only when strict paper-only lock is enabled (PAPER_MODE_REQUIRED=true).
        By default follows OpenAlgo server mode (LIVE when server is LIVE, ANALYZE when server is ANALYZE)."""
        return os.getenv("PAPER_MODE_REQUIRED", "false").strip().lower() in ("1", "true", "yes")

    def verify_paper_mode(self) -> Tuple[bool, str]:
        """
        Pre-flight fail-closed verification via POST /api/v1/analyzer.
        Returns (True, "analyze") ONLY when:
          - HTTP 200 and JSON dict with status == "success"
          - data is a dict with analyze_mode is True (strict bool) and mode == "analyze"
        Never uses cached mode results or local environment fallbacks.
        """
        url = f"{self.host.rstrip('/')}/api/v1/analyzer"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        try:
            resp = self.session.post(
                url,
                json={"apikey": self.api_key},
                headers=headers,
                timeout=8,
            )
            if resp.status_code != 200:
                return False, f"ANALYZER_HTTP_{resp.status_code}"
            payload = resp.json()
        except Exception as exc:
            return False, f"ANALYZER_UNAVAILABLE:{exc}"

        if not isinstance(payload, dict) or payload.get("status") != "success":
            return False, f"ANALYZER_MALFORMED_STATUS:{payload!r}"

        data = payload.get("data")
        if not isinstance(data, dict):
            return False, "ANALYZER_MALFORMED_DATA"

        analyze_flag = data.get("analyze_mode")
        mode_raw = data.get("mode")
        mode_str = mode_raw.strip().lower() if isinstance(mode_raw, str) else ""

        if analyze_flag is True and mode_str == "analyze":
            return True, "analyze"
        if analyze_flag is False or mode_str == "live":
            return False, "live"
        return False, f"ANALYZER_UNIDENTIFIED_MODE:{analyze_flag!r}/{mode_raw!r}"

    @staticmethod
    def _parse_expiry_date(exp_str: Any) -> Optional[datetime]:
        """Parses exchange contract expiry string into naive datetime; returns None if invalid."""
        if not exp_str or not isinstance(exp_str, str):
            return None
        clean = exp_str.strip()
        for fmt in ("%d-%b-%y", "%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%B-%Y", "%d-%B-%y"):
            try:
                return datetime.strptime(clean, fmt)
            except ValueError:
                continue
        return None

    def _validate_contract_master(self, contract_symbol: str, search_lot: int, search_exp: datetime) -> Optional[Dict[str, Any]]:
        """
        Cross-validates candidate contract against /api/v1/symbol contract master.
        Verifies symbol, exchange, instrument type, expiry, and positive lot size.
        """
        url = f"{self.host.rstrip('/')}/api/v1/symbol"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        payload = {"apikey": self.api_key, "symbol": contract_symbol, "exchange": EXCHANGE}
        today_ist = get_current_ist().date()

        try:
            resp = self.session.post(url, json=payload, headers=headers, timeout=10)
            if resp.status_code != 200:
                logger.warning(f"⚠️ Contract master /api/v1/symbol HTTP {resp.status_code} for {contract_symbol}: {resp.text}")
                return None
            res_json = resp.json()
            if not isinstance(res_json, dict) or res_json.get("status") != "success":
                logger.warning(f"⚠️ Contract master returned non-success for {contract_symbol}: {res_json}")
                return None
            master = res_json.get("data")
            if not isinstance(master, dict):
                logger.warning(f"⚠️ Contract master payload invalid for {contract_symbol}: {master}")
                return None

            m_sym = str(master.get("symbol") or "").strip().upper()
            m_exch = str(master.get("exchange") or "").strip().upper()
            m_inst = str(master.get("instrumenttype") or master.get("instrument_type") or "").strip().upper()
            m_exp_dt = self._parse_expiry_date(master.get("expiry"))
            m_lot_raw = master.get("lotsize") if master.get("lotsize") is not None else master.get("lot_size")
            m_tick_raw = master.get("tick_size")

            if m_sym != contract_symbol.upper() or m_exch != EXCHANGE or m_inst not in ALLOWED_FUTURES_TYPES:
                logger.warning(
                    f"⚠️ Contract master mismatch for {contract_symbol}: sym={m_sym}, exch={m_exch}, inst={m_inst}"
                )
                return None
            if m_exp_dt is None or m_exp_dt.date() < today_ist:
                logger.warning(f"⚠️ Contract master expired/invalid expiry for {contract_symbol}: {master.get('expiry')}")
                return None
            try:
                m_lot = int(float(m_lot_raw))
            except (TypeError, ValueError):
                m_lot = 0
            if m_lot <= 0 or m_lot != search_lot:
                logger.warning(
                    f"⚠️ Contract master lot size invalid/mismatch for {contract_symbol}: master={m_lot}, search={search_lot}"
                )
                return None
            try:
                m_tick = float(m_tick_raw) if m_tick_raw is not None else TICK_SIZE
            except (TypeError, ValueError):
                m_tick = TICK_SIZE
            if m_tick <= 0:
                m_tick = TICK_SIZE

            return {
                "contract": m_sym,
                "exchange": m_exch,
                "instrument_type": m_inst,
                "lot_size": m_lot,
                "tick_size": m_tick,
                "expiry": m_exp_dt.strftime("%Y-%m-%d"),
                "cached_date": today_ist.strftime("%Y-%m-%d"),
            }
        except Exception as e:
            logger.warning(f"⚠️ Contract master validation failed for {contract_symbol}: {e}")
            return None

    def validate_contract_for_entry(self, symbol: str, contract_info: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
        """Strictly validates expiry, exchange, instrument type, and lot size before BUY submission."""
        if not isinstance(contract_info, dict):
            return False, "MISSING_CONTRACT_INFO"
        contract = str(contract_info.get("contract") or "").strip().upper()
        exch = str(contract_info.get("exchange") or "").strip().upper()
        inst = str(contract_info.get("instrument_type") or "").strip().upper()
        exp_dt = self._parse_expiry_date(contract_info.get("expiry"))
        lot_raw = contract_info.get("lot_size")
        try:
            lot_sz = int(lot_raw)
        except (TypeError, ValueError):
            lot_sz = 0

        if not contract or not contract.startswith(symbol.upper()) or not contract.endswith("FUT"):
            return False, f"INVALID_CONTRACT_SYMBOL ({contract})"
        if exch != EXCHANGE:
            return False, f"INVALID_EXCHANGE ({exch} != {EXCHANGE})"
        if inst not in ALLOWED_FUTURES_TYPES:
            return False, f"INVALID_INSTRUMENT_TYPE ({inst})"
        today_ist = get_current_ist().date()
        if exp_dt is None or exp_dt.date() < today_ist:
            return False, f"INVALID_OR_EXPIRED_EXPIRY ({contract_info.get('expiry')})"
        if lot_sz <= 0:
            return False, f"INVALID_LOT_SIZE ({lot_raw})"
        return True, "OK"

    def resolve_contract(self, symbol: str) -> Optional[Dict[str, Any]]:
        """
        Resolves and validates active near-month NFO futures contract dynamically.
        Fail-closed: returns None if search or contract-master validation fails.
        """
        today_ist = get_current_ist().date()
        today_str = today_ist.strftime("%Y-%m-%d")

        cached = self.contract_cache.get(symbol)
        if cached:
            exp_dt = self._parse_expiry_date(cached.get("expiry"))
            if cached.get("cached_date") == today_str and exp_dt and exp_dt.date() >= today_ist:
                ok, _ = self.validate_contract_for_entry(symbol, cached)
                if ok:
                    return cached
            self.contract_cache.pop(symbol, None)

        url = f"{self.host.rstrip('/')}/api/v1/search"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        payload = {"apikey": self.api_key, "query": symbol, "exchange": EXCHANGE}
        sym_upper = symbol.upper()
        fut_pattern = re.compile(rf"^{re.escape(sym_upper)}\d{{2}}[A-Z]{{3}}\d{{2}}FUT$")

        for attempt in range(2):
            try:
                resp = self.session.post(url, json=payload, headers=headers, timeout=25)
                if resp.status_code != 200:
                    logger.warning(f"⚠️ Contract search HTTP {resp.status_code} for {symbol}: {resp.text}")
                    break

                res_json = resp.json()
                if not isinstance(res_json, dict) or res_json.get("status") != "success":
                    logger.warning(f"⚠️ Contract search non-success for {symbol}: {res_json}")
                    break

                data = res_json.get("data")
                if not isinstance(data, list):
                    logger.warning(f"⚠️ Contract search invalid data payload for {symbol}")
                    break

                valid = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    c_sym = str(item.get("symbol") or "").strip().upper()
                    c_exch = str(item.get("exchange") or "").strip().upper()
                    c_inst = str(item.get("instrumenttype") or item.get("instrument_type") or "").strip().upper()
                    c_name = str(item.get("name") or "").strip().upper()

                    if c_exch != EXCHANGE or c_inst not in ALLOWED_FUTURES_TYPES:
                        continue
                    if not (c_sym.startswith(sym_upper) and c_sym.endswith("FUT")):
                        continue
                    if c_name and c_name != sym_upper:
                        continue
                    if not c_name and not fut_pattern.match(c_sym):
                        continue

                    lot_raw = item.get("lotsize") if item.get("lotsize") is not None else item.get("lot_size")
                    try:
                        lot = int(float(lot_raw))
                    except (TypeError, ValueError):
                        lot = 0
                    if lot <= 0:
                        continue

                    exp_dt = self._parse_expiry_date(item.get("expiry"))
                    if exp_dt is None or exp_dt.date() < today_ist:
                        continue

                    valid.append((exp_dt, c_sym, lot))

                if not valid:
                    logger.warning(f"⚠️ [FAIL-CLOSED] Search for {symbol} returned no valid active NFO futures contracts.")
                    break

                valid.sort(key=lambda x: x[0])
                near_exp, contract_symbol, lot_sz = valid[0]
                verified = self._validate_contract_master(contract_symbol, lot_sz, near_exp)
                if verified:
                    self.contract_cache[symbol] = verified
                    logger.info(
                        f"✅ Verified active NFO contract for {symbol}: {verified['contract']} "
                        f"(Lot Size: {verified['lot_size']}, Expiry: {verified['expiry']})"
                    )
                    return verified

                logger.warning(f"⚠️ [FAIL-CLOSED] Contract master validation failed for {symbol} ({contract_symbol}).")
                break

            except requests.exceptions.Timeout as te:
                if attempt == 0:
                    logger.warning(f"⚠️ Contract search timed out for {symbol} (attempt 1/2), retrying in 1s...")
                    time.sleep(1.0)
                    continue
                logger.warning(f"⚠️ Contract search error for {symbol}: {te}")
            except Exception as e:
                logger.warning(f"⚠️ Contract search error for {symbol}: {e}")
                break

        return None

    def pre_resolve_contracts(self):
        """Pre-resolves all universe contracts sequentially at startup."""
        logger.info(f"🔄 Pre-resolving active NFO contracts for {len(self.symbols)} symbols...")
        for sym in self.symbols:
            self.resolve_contract(sym)
            time.sleep(ORDER_PACING_DELAY_SEC)

    def _validate_and_trim_candles(self, df_raw: pd.DataFrame, symbol: str, now_ist: datetime, limit: Optional[int]) -> Optional[pd.DataFrame]:
        """Filters completed candles and enforces stale-data rejection on both fresh and cached feeds."""
        df_completed = filter_completed_candles(df_raw, now_ist)
        if df_completed.empty:
            return None

        last_candle_time = _to_ist_datetime(df_completed.index[-1])
        is_active, _ = is_nfo_trading_time(now_ist)
        if is_active:
            candle_age_sec = calculate_market_trading_seconds_elapsed(last_candle_time, now_ist)
            if candle_age_sec > STALE_DATA_TIMEOUT_SEC:
                logger.warning(
                    f"⚠️ [STALE DATA] Latest completed candle for {symbol} is {candle_age_sec/60:.1f}m old ({last_candle_time}). Skipping."
                )
                return None

        if limit and len(df_completed) > limit:
            return df_completed.tail(limit)
        return df_completed

    def fetch_historical_candles(self, symbol: str, limit: int = DEFAULT_HISTORY_LIMIT) -> Optional[pd.DataFrame]:
        """
        Fetches historical candles strictly from OpenAlgo API (/api/v1/history).
        Zero research CSV fallback. Fails closed if data unavailable.
        """
        pos = self.state_mgr.state.get("positions", {}).get(symbol)
        contract_info = self.resolve_contract(symbol)
        trading_sym = (contract_info.get("contract") if contract_info else None) or (pos.get("contract") if pos else None)

        now_ist = get_current_ist()
        cached_ready = symbol in self.candle_cache and len(self.candle_cache[symbol]) >= 55
        time_since_fetch = time.time() - self.last_candle_fetch_time.get(symbol, 0.0)

        is_rollover_minute = (now_ist.minute in (15, 16, 17))
        if cached_ready and time_since_fetch < 120 and not is_rollover_minute:
            return self._validate_and_trim_candles(self.candle_cache[symbol], symbol, now_ist, limit)

        self.last_candle_fetch_time[symbol] = time.time()

        candidates: List[Tuple[str, str]] = []
        if trading_sym:
            candidates.append((trading_sym, EXCHANGE))
        candidates.append((symbol, "NSE"))

        start_date = (now_ist - timedelta(days=MIN_HISTORY_CALENDAR_DAYS)).strftime("%Y-%m-%d")
        end_date = now_ist.strftime("%Y-%m-%d")

        url = f"{self.host.rstrip('/')}/api/v1/history"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}

        df_live = None
        for sym_cand, exch in candidates:
            payload = {
                "apikey": self.api_key,
                "symbol": sym_cand,
                "exchange": exch,
                "interval": INTERVAL,
                "start_date": start_date,
                "end_date": end_date,
            }

            for attempt in range(1, 3):
                try:
                    resp = self.session.post(url, json=payload, headers=headers, timeout=8)
                    if resp.status_code == 200:
                        res_json = resp.json()
                        candles = res_json.get("data") or res_json.get("candles", [])
                        if candles:
                            df_live = pd.DataFrame(candles)
                            break
                    else:
                        logger.debug(f"History API HTTP {resp.status_code} for {symbol} ({sym_cand}:{exch}): {resp.text}")
                except Exception as e:
                    logger.debug(f"Attempt {attempt}/2 error fetching history for {symbol}: {e}")
                    time.sleep(0.5)

            if df_live is not None and not df_live.empty:
                break

        if df_live is None or df_live.empty:
            logger.warning(f"⚠️ [FAIL-CLOSED] No historical candles returned for {symbol}. Skipping evaluation.")
            return None

        df_live.columns = [str(c).strip().lower() for c in df_live.columns]
        if "timestamp" in df_live.columns:
            if pd.api.types.is_numeric_dtype(df_live["timestamp"]):
                df_live["date"] = pd.to_datetime(df_live["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
            else:
                df_live["date"] = pd.to_datetime(df_live["timestamp"], utc=True)
                df_live["date"] = df_live["date"].dt.tz_localize(IST) if df_live["date"].dt.tz is None else df_live["date"].dt.tz_convert(IST)
        elif "date" in df_live.columns:
            df_live["date"] = pd.to_datetime(df_live["date"], utc=True)
            df_live["date"] = df_live["date"].dt.tz_localize(IST) if df_live["date"].dt.tz is None else df_live["date"].dt.tz_convert(IST)

        df_live = df_live.sort_values("date").set_index("date")
        for col in ["open", "high", "low", "close"]:
            if col in df_live.columns:
                df_live[col] = df_live[col].astype(float)
        if "volume" in df_live.columns:
            df_live["volume"] = df_live["volume"].astype(float)

        if symbol in self.candle_cache and not self.candle_cache[symbol].empty:
            combined = pd.concat([self.candle_cache[symbol], df_live])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
            self.candle_cache[symbol] = combined
        else:
            self.candle_cache[symbol] = df_live

        return self._validate_and_trim_candles(self.candle_cache[symbol], symbol, now_ist, limit)

    def cancel_order(self, order_id: str) -> bool:
        """Attempts to cancel an active order via OpenAlgo API (/api/v1/cancelorder)."""
        url = f"{self.host.rstrip('/')}/api/v1/cancelorder"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        payload = {"apikey": self.api_key, "orderid": order_id, "strategy": STRATEGY_NAME}
        try:
            resp = self.session.post(url, json=payload, headers=headers, timeout=8)
            if resp.status_code == 200:
                logger.info(f"ℹ️ Order cancel request sent for {order_id}: {resp.text}")
                return True
        except Exception as e:
            logger.warning(f"Error cancelling order {order_id}: {e}")
        return False

    def submit_and_verify_market_order(
        self,
        action: str,
        contract: str,
        quantity: int,
        max_poll_sec: int = MAX_ORDER_POLL_SEC,
        symbol: Optional[str] = None,
        order_meta: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, Optional[str], Optional[float], int, str]:
        """
        Dispatches order and polls /api/v1/orderstatus to verify actual broker fill.
        Cancels unfilled remainders on partial fills. Cancels and tracks unresolved timeouts.
        Returns: (success, order_id, fill_price, filled_quantity, status_message)
        """
        if self._is_paper_mode_required():
            mode_ok, mode_info = self.verify_paper_mode()
            if not mode_ok:
                logger.critical(
                    f"🛑 [PAPER GUARD BLOCKED ORDER] {action.upper()} {quantity} {contract} "
                    f"blocked because OpenAlgo mode is '{mode_info}'."
                )
                return False, None, None, 0, f"PAPER_MODE_GUARD_BLOCKED:{mode_info}"

        url = f"{self.host.rstrip('/')}/api/v1/placeorder"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        payload = {
            "apikey": self.api_key,
            "strategy": STRATEGY_NAME,
            "symbol": contract,
            "action": action.upper(),
            "exchange": EXCHANGE,
            "pricetype": "MARKET",
            "product": PRODUCT,
            "quantity": quantity
        }

        try:
            resp = self.session.post(url, json=payload, headers=headers, timeout=15)
            if resp.status_code != 200:
                return False, None, None, 0, f"HTTP_POST_FAILED_{resp.status_code}: {resp.text}"

            res_json = resp.json()
            if res_json.get("status") != "success":
                return False, None, None, 0, f"ORDER_PLACEMENT_REJECTED: {res_json.get('message', res_json)}"

            order_id = str(res_json.get("orderid") or res_json.get("order_id") or "")
            if not order_id:
                return False, None, None, 0, "MISSING_ORDER_ID_IN_RESPONSE"

        except Exception as e:
            return False, None, None, 0, f"SUBMISSION_EXCEPTION: {e}"

        status_url = f"{self.host.rstrip('/')}/api/v1/orderstatus"
        status_payload = {"apikey": self.api_key, "orderid": order_id, "strategy": STRATEGY_NAME}

        start_time = time.time()
        poll_interval = 0.5
        while time.time() - start_time < max_poll_sec:
            try:
                s_resp = self.session.post(status_url, json=status_payload, headers=headers, timeout=8)
                if s_resp.status_code == 200:
                    s_data = s_resp.json()
                    data_obj = (s_data.get("data") or s_data) if isinstance(s_data, dict) else {}
                    order_status = str(data_obj.get("order_status") or data_obj.get("status") or "").upper().strip()
                    raw_filled = (
                        data_obj.get("filled_quantity")
                        if data_obj.get("filled_quantity") is not None
                        else data_obj.get("filled_qty")
                    )
                    filled_qty = int(float(raw_filled)) if raw_filled is not None else 0
                    avg_px = float(data_obj.get("average_price") or data_obj.get("price") or 0.0)

                    if order_status in ["FILLED", "COMPLETE", "TRADED", "COMPLETED"]:
                        if raw_filled is None:
                            actual_qty = int(float(data_obj.get("quantity") or quantity))
                        else:
                            actual_qty = filled_qty
                        if actual_qty > 0:
                            return True, order_id, avg_px, actual_qty, "FILLED"
                    elif order_status in ["REJECTED", "CANCELLED", "CANCELED"]:
                        reject_reason = data_obj.get("rejection_reason") or data_obj.get("message") or order_status
                        return False, order_id, None, 0, f"BROKER_REJECTED: {reject_reason}"
                    elif order_status in ["PARTIALLY_FILLED"]:
                        if filled_qty > 0:
                            logger.warning(f"⚠️ [PARTIAL FILL] Order {order_id} filled {filled_qty}/{quantity}. Cancelling remainder.")
                            self.cancel_order(order_id)
                            time.sleep(0.5)
                            try:
                                f_resp = self.session.post(status_url, json=status_payload, headers=headers, timeout=5)
                                if f_resp.status_code == 200:
                                    f_json = f_resp.json()
                                    f_data = (f_json.get("data") or f_json) if isinstance(f_json, dict) else {}
                                    if isinstance(f_data, dict):
                                        f_raw = f_data.get("filled_quantity") if f_data.get("filled_quantity") is not None else f_data.get("filled_qty")
                                        if f_raw is not None and int(float(f_raw)) > 0:
                                            filled_qty = int(float(f_raw))
                                        if float(f_data.get("average_price") or 0.0) > 0:
                                            avg_px = float(f_data.get("average_price"))
                            except Exception:
                                pass
                            return True, order_id, avg_px, filled_qty, "PARTIALLY_FILLED_REMAINDER_CANCELLED"

            except Exception as e:
                logger.debug(f"Order status poll error: {e}")

            time.sleep(poll_interval)

        # Timeout handling: Cancel immediately to prevent late execution
        logger.warning(f"⚠️ [ORDER TIMEOUT] Order {order_id} timed out after {max_poll_sec}s. Dispatching cancel...")
        self.cancel_order(order_id)
        time.sleep(0.5)
        try:
            f_resp = self.session.post(status_url, json=status_payload, headers=headers, timeout=5)
            if f_resp.status_code == 200:
                f_json = f_resp.json()
                f_data = (f_json.get("data") or f_json) if isinstance(f_json, dict) else {}
                final_status = str(f_data.get("order_status") or f_data.get("status") or "").upper().strip()
                f_raw = f_data.get("filled_quantity") if f_data.get("filled_quantity") is not None else f_data.get("filled_qty")
                final_filled = int(float(f_raw)) if f_raw is not None else 0
                final_px = float(f_data.get("average_price") or f_data.get("price") or 0.0)
                if final_status in ["FILLED", "COMPLETE", "TRADED", "COMPLETED"]:
                    actual_q = final_filled if f_raw is not None else int(float(f_data.get("quantity") or quantity))
                    if actual_q > 0:
                        return True, order_id, final_px, actual_q, "FILLED"
                elif final_status == "PARTIALLY_FILLED" and final_filled > 0:
                    return True, order_id, final_px, final_filled, "PARTIALLY_FILLED_REMAINDER_CANCELLED"
                elif final_status in ["CANCELLED", "CANCELED", "REJECTED"] and final_filled == 0:
                    return False, order_id, None, 0, f"BROKER_{final_status}"
                elif final_status in ["CANCELLED", "CANCELED"] and final_filled > 0:
                    return True, order_id, final_px, final_filled, "PARTIALLY_FILLED_REMAINDER_CANCELLED"
        except Exception:
            pass

        # Unresolved order: persist to pending_orders to block subsequent trades
        pending_orders = self.state_mgr.state.get("pending_orders", {})
        pending_entry: Dict[str, Any] = {
            "symbol": symbol,
            "contract": contract,
            "action": action.upper(),
            "quantity": quantity,
            "strategy": STRATEGY_NAME,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        if order_meta:
            pending_entry.update(order_meta)
        pending_orders[order_id] = pending_entry
        self.state_mgr.state["pending_orders"] = pending_orders
        self.state_mgr.save_state()
        send_telegram_alert(f"🚨 <b>ORDER INDETERMINATE TIMEOUT</b>\nOrder ID: <code>{order_id}</code> ({action} {quantity} {contract}). Manual review required.")
        return False, order_id, None, 0, "ORDER_VERIFICATION_TIMEOUT_UNRESOLVED"

    @staticmethod
    def _parse_broker_qty(item: Dict[str, Any], keys: Tuple[str, ...] = ("quantity", "netqty", "net_qty")) -> Optional[int]:
        """Safely parses integer net quantity from broker payload without treating '0' as falsy."""
        for k in keys:
            val = item.get(k)
            if val is not None and str(val).strip() != "":
                try:
                    num = float(val)
                    if not np.isfinite(num):
                        return None
                    return int(round(num))
                except (TypeError, ValueError):
                    return None
        return 0

    def _contract_belongs_to_universe(self, contract_sym: str) -> bool:
        c_up = str(contract_sym or "").strip().upper()
        if not c_up.endswith("FUT"):
            return False
        return any(c_up.startswith(u.upper()) for u in self.symbols)

    def _fetch_attributed_positions(self) -> Optional[Dict[str, Any]]:
        """Best-effort fetch of /api/v1/positions/attributed for same-contract strategy isolation."""
        url = f"{self.host.rstrip('/')}/api/v1/positions/attributed"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        try:
            resp = self.session.post(
                url,
                json={"apikey": self.api_key, "strategy": STRATEGY_NAME},
                headers=headers,
                timeout=8,
            )
            if resp.status_code != 200:
                return None
            res_json = resp.json()
            if not isinstance(res_json, dict) or res_json.get("status") != "success":
                return None
            data = res_json.get("data")
            if isinstance(data, dict) and isinstance(data.get("positions"), list):
                return data
        except Exception as e:
            logger.debug(f"Attributed positions lookup skipped: {e}")
        return None

    def _fetch_orderbook_orders(self) -> Optional[List[Dict[str, Any]]]:
        """Best-effort fetch of /api/v1/orderbook to attribute manual/UI vs strategy exits."""
        url = f"{self.host.rstrip('/')}/api/v1/orderbook"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        try:
            resp = self.session.post(url, json={"apikey": self.api_key}, headers=headers, timeout=8)
            if resp.status_code != 200:
                return None
            res_json = resp.json()
            if not isinstance(res_json, dict) or res_json.get("status") != "success":
                return None
            data = res_json.get("data")
            if isinstance(data, dict) and isinstance(data.get("orders"), list):
                return [o for o in data["orders"] if isinstance(o, dict)]
            if isinstance(data, list) and all(isinstance(o, dict) and ("orderid" in o or "order_id" in o or "order_status" in o) for o in data):
                return data
        except Exception as e:
            logger.debug(f"Orderbook lookup skipped: {e}")
        return None

    def _has_unresolved_pending_order(
        self, symbol: str, contract: Optional[str] = None, action: Optional[str] = None
    ) -> bool:
        """Returns True if pending_orders contains an unresolved order for symbol/contract."""
        pending_orders = self.state_mgr.state.get("pending_orders", {})
        if not isinstance(pending_orders, dict) or not pending_orders:
            return False
        sym_up = str(symbol or "").strip().upper()
        con_up = str(contract or "").strip().upper()
        act_up = str(action or "").strip().upper()
        for p_info in pending_orders.values():
            if not isinstance(p_info, dict):
                continue
            p_act = str(p_info.get("action") or "").strip().upper()
            if act_up and p_act != act_up:
                continue
            p_sym = str(p_info.get("symbol") or "").strip().upper()
            p_con = str(p_info.get("contract") or "").strip().upper()
            if (con_up and p_con == con_up) or (sym_up and p_sym == sym_up):
                return True
        return False

    @staticmethod
    def _is_filled_status(status_val: Any) -> bool:
        return str(status_val or "").upper().strip() in {"FILLED", "COMPLETE", "TRADED", "COMPLETED"}

    @staticmethod
    def _is_rejected_or_cancelled(status_val: Any) -> bool:
        return str(status_val or "").upper().strip() in {"REJECTED", "CANCELLED", "CANCELED"}

    def _record_strategy_exit(
        self,
        symbol: str,
        pos: Dict[str, Any],
        exit_price: float,
        filled_qty: int,
        exit_reason: str,
        order_id: Optional[str] = None,
        candle_time: Optional[str] = None,
    ) -> float:
        """Records a verified strategy-generated exit into trade_history, recent_strategy_exits, and daily_pnl."""
        entry_price = float(pos.get("entry_price") or 0.0)
        actual_exit_px = float(exit_price) if (exit_price and exit_price > 0) else float(pos.get("last_ltp") or entry_price)
        trade_pnl = (actual_exit_px - entry_price) * int(filled_qty)

        cur_daily_pnl = float(self.state_mgr.state.get("daily_pnl", 0.0)) + trade_pnl
        self.state_mgr.state["daily_pnl"] = cur_daily_pnl

        exit_ts = get_current_ist().isoformat()
        trade_rec = {
            "symbol": symbol,
            "contract": pos.get("contract"),
            "entry_time": pos.get("entry_time"),
            "exit_time": exit_ts,
            "entry_price": entry_price,
            "exit_price": actual_exit_px,
            "quantity": int(filled_qty),
            "pnl": round(trade_pnl, 2),
            "exit_reason": exit_reason,
            "exit_classification": STRATEGY_EXIT_CLASSIFICATION,
            "order_id": order_id,
            "candle_time": candle_time,
        }
        trade_history = self.state_mgr.state.get("trade_history", [])
        trade_history.append(trade_rec)
        self.state_mgr.state["trade_history"] = trade_history

        recent_exits = self.state_mgr.state.get("recent_strategy_exits", {})
        recent_exits[symbol] = {
            "contract": pos.get("contract"),
            "order_id": order_id,
            "exit_time": exit_ts,
            "entry_time": pos.get("entry_time"),
            "exit_reason": exit_reason,
            "exit_classification": STRATEGY_EXIT_CLASSIFICATION,
        }
        self.state_mgr.state["recent_strategy_exits"] = recent_exits
        return trade_pnl

    def _verify_strategy_exit_and_source(
        self,
        symbol: str,
        pos: Dict[str, Any],
        orderbook_orders: Optional[List[Dict[str, Any]]],
        attributed_data: Optional[Dict[str, Any]],
    ) -> Tuple[bool, str]:
        """
        Determines whether a broker closure was caused by an Ichimoku strategy-generated SELL
        or by a manual/external square-off (FYERS terminal/mobile vs OpenAlgo UI).
        Returns: (is_verified_strategy_exit, source_label)
        """
        contract = str(pos.get("contract") or "").upper()
        entry_time = str(pos.get("entry_time") or "")
        recent_exit = self.state_mgr.state.get("recent_strategy_exits", {}).get(symbol)
        if isinstance(recent_exit, dict) and str(recent_exit.get("contract") or "").upper() == contract:
            if not entry_time or str(recent_exit.get("entry_time") or "") == entry_time:
                return True, STRATEGY_EXIT_CLASSIFICATION

        # Check orderbook for completed SELL matching our strategy or exit_order_id
        exit_oid = str(pos.get("exit_order_id") or "")
        saw_ui_exit = False
        saw_external_sell = False
        if orderbook_orders is not None:
            for ord_row in orderbook_orders:
                o_sym = str(ord_row.get("symbol") or "").strip().upper()
                o_exch = str(ord_row.get("exchange") or "").strip().upper()
                o_act = str(ord_row.get("action") or ord_row.get("transaction_type") or "").strip().upper()
                if o_sym != contract or (o_exch and o_exch != EXCHANGE) or o_act != "SELL":
                    continue
                if not self._is_filled_status(ord_row.get("order_status") or ord_row.get("status")):
                    continue
                o_id = str(ord_row.get("orderid") or ord_row.get("order_id") or "")
                o_strat = str(ord_row.get("strategy") or "").strip()
                if (exit_oid and o_id == exit_oid) or o_strat.upper() == STRATEGY_NAME.upper():
                    return True, STRATEGY_EXIT_CLASSIFICATION
                if "UI" in o_strat.upper() or "CLOSEPOSITION" in o_strat.upper() or "SQUAREOFF" in o_strat.upper():
                    saw_ui_exit = True
                else:
                    saw_external_sell = True

        # Check OpenAlgo attributed closed_positions if available
        if isinstance(attributed_data, dict):
            for cp in attributed_data.get("closed_positions", []) or []:
                if not isinstance(cp, dict):
                    continue
                cp_sym = str(cp.get("symbol") or "").strip().upper()
                if cp_sym != contract:
                    continue
                cp_strat = str(cp.get("strategy") or "").strip()
                cp_reason = str(cp.get("exit_reason") or "").strip().upper()
                if cp_strat.upper() == STRATEGY_NAME.upper() and cp_reason not in {"UI", "MANUAL", "SQUAREOFF"}:
                    return True, STRATEGY_EXIT_CLASSIFICATION
                if cp_reason in {"UI", "SQUAREOFF"} or "UI" in cp_strat.upper():
                    saw_ui_exit = True
                elif cp_reason == "MANUAL" or "MANUAL" in cp_strat.upper():
                    saw_external_sell = True

        if saw_ui_exit:
            return False, "OPENALGO_UI"
        if saw_external_sell:
            return False, "FYERS_TERMINAL_OR_EXTERNAL"
        if orderbook_orders is not None or attributed_data is not None:
            return False, "FYERS_TERMINAL_OR_EXTERNAL"
        return False, "UNKNOWN_EXTERNAL"

    def reconcile_positionbook(self) -> Dict[str, Any]:
        """
        Synchronizes local state with broker positionbook (/api/v1/positionbook).
        Handles positive, zero, and negative broker quantities explicitly, verifies pending
        and completed strategy orders before classifying MANUAL_OR_EXTERNAL_EXIT, isolates
        external/other-strategy positions, and persists reconciliation status atomically.
        """
        now_utc_iso = datetime.now(timezone.utc).isoformat()
        now_ist = get_current_ist()
        url = f"{self.host.rstrip('/')}/api/v1/positionbook"
        headers = {"X-API-Key": self.api_key} if self.api_key else {}

        try:
            resp = self.session.post(url, json={"apikey": self.api_key}, headers=headers, timeout=12)
            if resp.status_code != 200:
                logger.error(f"❌ Positionbook fetch failed HTTP {resp.status_code}. Setting reconciliation ambiguous.")
                self.state_mgr.state["reconciliation_ambiguous"] = True
                self.state_mgr.state["reconciliation_status"] = "API_FAILURE"
                self.state_mgr.state["last_reconciliation_time"] = now_utc_iso
                self.state_mgr.save_state()
                return {"status": "error", "message": resp.text, "ambiguous": True}
            res_json = resp.json()
            if not isinstance(res_json, dict) or res_json.get("status") != "success":
                logger.error("❌ Positionbook returned status != success. Setting reconciliation ambiguous.")
                self.state_mgr.state["reconciliation_ambiguous"] = True
                self.state_mgr.state["reconciliation_status"] = "API_FAILURE"
                self.state_mgr.state["last_reconciliation_time"] = now_utc_iso
                self.state_mgr.save_state()
                return {"status": "error", "message": "API status not success", "ambiguous": True}
            data = res_json.get("data")
            if not isinstance(data, list):
                logger.error("❌ Positionbook returned non-list data payload. Setting reconciliation ambiguous.")
                self.state_mgr.state["reconciliation_ambiguous"] = True
                self.state_mgr.state["reconciliation_status"] = "API_FAILURE"
                self.state_mgr.state["last_reconciliation_time"] = now_utc_iso
                self.state_mgr.save_state()
                return {"status": "error", "message": "Invalid positionbook data payload", "ambiguous": True}
        except Exception as e:
            logger.error(f"❌ Exception querying positionbook: {e}. Setting reconciliation ambiguous.")
            self.state_mgr.state["reconciliation_ambiguous"] = True
            self.state_mgr.state["reconciliation_status"] = "API_FAILURE"
            self.state_mgr.state["last_reconciliation_time"] = now_utc_iso
            self.state_mgr.save_state()
            return {"status": "error", "message": str(e), "ambiguous": True}

        positions = self.state_mgr.state.get("positions", {})
        tracked_contracts = {str(p.get("contract") or "").upper() for p in positions.values() if p.get("contract")}

        broker_active: Dict[str, int] = {}
        broker_zero: set = set()
        broker_negative: Dict[str, int] = {}
        invalid_qty_found = False

        for p in data:
            if not isinstance(p, dict):
                invalid_qty_found = True
                continue
            contract_sym = str(p.get("symbol") or "").strip().upper()
            exch = str(p.get("exchange") or "").strip().upper()
            prod = str(p.get("product") or "").strip().upper()
            qty = self._parse_broker_qty(p)
            if qty is None:
                if exch == EXCHANGE and prod == PRODUCT:
                    invalid_qty_found = True
                continue
            if exch == EXCHANGE and prod == PRODUCT:
                if qty > 0:
                    broker_active[contract_sym] = broker_active.get(contract_sym, 0) + qty
                elif qty == 0:
                    broker_zero.add(contract_sym)
                else:
                    broker_negative[contract_sym] = broker_negative.get(contract_sym, 0) + qty
            elif qty != 0:
                logger.debug(
                    f"ℹ️ [EXTERNAL POSITION IGNORED] {contract_sym} (Qty: {qty}, Exch: {exch}, Prod: {prod}) not owned by {STRATEGY_NAME}."
                )

        ambiguous_reasons: List[str] = []
        if invalid_qty_found:
            ambiguous_reasons.append("INVALID_BROKER_QTY")

        # Explicit abnormal negative quantity tracking on tracked or universe futures contracts
        abnormal_negative_contracts: Dict[str, int] = {}
        for neg_sym, neg_qty in broker_negative.items():
            if neg_sym in tracked_contracts or self._contract_belongs_to_universe(neg_sym):
                abnormal_negative_contracts[neg_sym] = neg_qty
                logger.critical(
                    f"🚨 [ABNORMAL NEGATIVE POSITION] Broker reports net qty {neg_qty} for {neg_sym}! "
                    f"Never classifying as flat. Blocking fresh entries."
                )
                send_telegram_alert(
                    f"🚨 <b>ABNORMAL NEGATIVE BROKER QUANTITY</b>\n"
                    f"Contract: <code>{neg_sym}</code> | Broker Net Qty: <code>{neg_qty}</code>\n"
                    f"Fresh entries blocked; tracked state preserved."
                )
                ambiguous_reasons.append("ABNORMAL_NEGATIVE_QTY")

        untracked_universe_contracts = {
            c_sym for c_sym in broker_active
            if c_sym not in tracked_contracts and self._contract_belongs_to_universe(c_sym)
        }
        orderbook_orders = self._fetch_orderbook_orders() if (positions or self.state_mgr.state.get("pending_orders")) else None
        attributed_data = self._fetch_attributed_positions() if (positions or untracked_universe_contracts) else None

        # Build strategy attribution map for same-contract isolation if available
        attributed_strategy_qty: Dict[str, int] = {}
        attributed_reconciled: Dict[str, str] = {}
        if isinstance(attributed_data, dict):
            for ap in attributed_data.get("positions", []) or []:
                if not isinstance(ap, dict):
                    continue
                if str(ap.get("strategy") or "").strip().upper() != STRATEGY_NAME.upper():
                    continue
                a_sym = str(ap.get("symbol") or "").strip().upper()
                a_exch = str(ap.get("exchange") or "").strip().upper()
                a_prod = str(ap.get("product") or "").strip().upper()
                if a_exch == EXCHANGE and a_prod == PRODUCT and a_sym:
                    attributed_strategy_qty[a_sym] = int(round(float(ap.get("signed_quantity") or 0)))
                    attributed_reconciled[a_sym] = str(ap.get("reconciliation_status") or "").upper()

        # Step 1: Proactively reconcile pending orders BEFORE missing-position classification
        pending_orders = self.state_mgr.state.get("pending_orders", {})
        if pending_orders:
            st_url = f"{self.host.rstrip('/')}/api/v1/orderstatus"
            for p_order_id, p_info in list(pending_orders.items()):
                p_contract = str(p_info.get("contract") or "").strip().upper()
                p_action = str(p_info.get("action") or "").strip().upper()
                p_sym = p_info.get("symbol") or next(
                    (s for s in self.symbols if p_contract.startswith(s.upper())),
                    None,
                )
                p_st = ""
                p_filled = 0
                p_avg_px = 0.0
                p_has_filled_field = False

                try:
                    p_resp = self.session.post(
                        st_url,
                        json={"apikey": self.api_key, "strategy": STRATEGY_NAME, "orderid": p_order_id},
                        headers=headers,
                        timeout=8,
                    )
                    if p_resp.status_code == 200:
                        pj = p_resp.json()
                        p_data = (pj.get("data") or pj) if isinstance(pj, dict) else {}
                        if isinstance(p_data, dict):
                            p_st = str(p_data.get("order_status") or p_data.get("status") or "").upper().strip()
                            raw_f = p_data.get("filled_quantity") if p_data.get("filled_quantity") is not None else p_data.get("filled_qty")
                            if raw_f is not None:
                                p_has_filled_field = True
                                p_filled = int(float(raw_f))
                            else:
                                p_filled = int(float(p_data.get("quantity") or p_info.get("quantity") or 0))
                            p_avg_px = float(p_data.get("average_price") or p_data.get("price") or 0.0)
                except Exception as e:
                    logger.debug(f"Error checking pending order {p_order_id}: {e}")

                # Fallback check against orderbook if orderstatus did not return terminal state
                if not (self._is_filled_status(p_st) or self._is_rejected_or_cancelled(p_st)) and orderbook_orders is not None:
                    for o_row in orderbook_orders:
                        if str(o_row.get("orderid") or o_row.get("order_id") or "") == str(p_order_id):
                            p_st = str(o_row.get("order_status") or o_row.get("status") or "").upper().strip()
                            raw_f = o_row.get("filled_quantity") if o_row.get("filled_quantity") is not None else o_row.get("filled_qty")
                            if raw_f is not None:
                                p_has_filled_field = True
                                p_filled = int(float(raw_f))
                            else:
                                p_filled = int(float(o_row.get("quantity") or p_info.get("quantity") or 0))
                            p_avg_px = float(o_row.get("average_price") or o_row.get("price") or p_avg_px)
                            break

                if self._is_filled_status(p_st):
                    if p_action == "SELL":
                        if p_sym and p_sym in positions:
                            pos = positions[p_sym]
                            qty_closed = p_filled if p_filled > 0 else int(pos.get("remaining_qty") or 0)
                            self._record_strategy_exit(
                                p_sym,
                                pos,
                                p_avg_px,
                                qty_closed,
                                p_info.get("exit_reason") or "PENDING_SELL_RECONCILED",
                                order_id=p_order_id,
                                candle_time=p_info.get("candle_time"),
                            )
                            rem = int(pos.get("remaining_qty") or 0) - qty_closed
                            if rem <= 0 or p_contract not in broker_active:
                                del positions[p_sym]
                            else:
                                pos["remaining_qty"] = rem
                        elif p_sym:
                            recent_exits = self.state_mgr.state.get("recent_strategy_exits", {})
                            recent_exits[p_sym] = {
                                "contract": p_contract,
                                "order_id": p_order_id,
                                "exit_time": now_ist.isoformat(),
                                "exit_reason": "PENDING_SELL_RECONCILED",
                                "exit_classification": STRATEGY_EXIT_CLASSIFICATION,
                            }
                            self.state_mgr.state["recent_strategy_exits"] = recent_exits
                        del pending_orders[p_order_id]
                        logger.info(f"✅ [RECONCILIATION] Pending SELL {p_order_id} ({p_contract}) confirmed {p_st}.")
                    elif p_action == "BUY":
                        qty_bought = p_filled if (p_filled > 0 or not p_has_filled_field) else 0
                        if p_contract in broker_active and p_sym and qty_bought > 0 and p_avg_px > 0:
                            if p_sym not in positions:
                                entry_atr = float(p_info.get("atr") or 0.0)
                                if entry_atr <= 0:
                                    entry_atr = p_avg_px * 0.015
                                tick_sz = float(p_info.get("tick_size") or TICK_SIZE)
                                sl_px = round_to_tick(p_avg_px - (STOP_LOSS_ATR_MULT * entry_atr), tick_sz)
                                tp_px = round_to_tick(p_avg_px + (PROFIT_TARGET_ATR_MULT * entry_atr), tick_sz)
                                positions[p_sym] = {
                                    "contract": p_contract,
                                    "entry_time": p_info.get("timestamp") or now_utc_iso,
                                    "entry_price": p_avg_px,
                                    "stop_price": sl_px,
                                    "target_price": tp_px,
                                    "initial_qty": qty_bought,
                                    "remaining_qty": qty_bought,
                                    "target_banked": False,
                                    "runner_active": False,
                                    "runner_floor": sl_px,
                                    "sector": p_info.get("sector") or SECTOR_MAP.get(p_sym, "OTHER"),
                                    "order_id": p_order_id,
                                }
                            del pending_orders[p_order_id]
                            logger.info(f"✅ [RECONCILIATION] Pending BUY {p_order_id} ({p_contract}) reconciled into tracked positions.")
                        else:
                            ambiguous_reasons.append("UNRECONCILED_PENDING_BUY_FILL")
                            logger.error(
                                f"🚨 [AMBIGUOUS PENDING BUY] Pending BUY {p_order_id} ({p_contract}) reported {p_st} "
                                f"but could not reconcile safely (broker_qty={broker_active.get(p_contract, 0)}, avg_px={p_avg_px})."
                            )
                elif self._is_rejected_or_cancelled(p_st):
                    if p_has_filled_field and p_filled > 0 and p_action == "SELL" and p_sym and p_sym in positions:
                        pos = positions[p_sym]
                        self._record_strategy_exit(
                            p_sym,
                            pos,
                            p_avg_px,
                            p_filled,
                            p_info.get("exit_reason") or "PENDING_SELL_PARTIAL_RECONCILED",
                            order_id=p_order_id,
                            candle_time=p_info.get("candle_time"),
                        )
                        rem = int(pos.get("remaining_qty") or 0) - p_filled
                        if rem <= 0 or p_contract not in broker_active:
                            del positions[p_sym]
                        else:
                            pos["remaining_qty"] = rem
                        logger.info(
                            f"✅ [RECONCILIATION] Cancelled pending SELL {p_order_id} ({p_contract}) recorded partial fill {p_filled}."
                        )
                    else:
                        logger.info(f"ℹ️ [RECONCILIATION] Pending order {p_order_id} ({p_action} {p_contract}) confirmed {p_st}. Clearing.")
                    del pending_orders[p_order_id]
                else:
                    ambiguous_reasons.append("PENDING_ORDER_UNRESOLVED")
                    logger.warning(f"⚠️ [RECONCILIATION] Pending order {p_order_id} ({p_action} {p_contract}) still unresolved.")

        # Step 2: Reconcile tracked positions against broker net quantities and attribution
        manual_locks = self.state_mgr.state.get("manual_exit_locks", {})
        manual_events = self.state_mgr.state.get("manual_exit_events", [])

        for sym, pos in list(positions.items()):
            contract = str(pos.get("contract") or "").strip().upper()
            if contract in broker_negative:
                # Never classify negative broker quantity as flat
                continue

            if contract not in broker_active:
                if self._has_unresolved_pending_order(sym, contract, action="SELL"):
                    if "PENDING_ORDER_UNRESOLVED" not in ambiguous_reasons:
                        ambiguous_reasons.append("PENDING_ORDER_UNRESOLVED")
                    logger.warning(
                        f"⏳ [DEFERRED RECONCILIATION] {sym} ({contract}) is flat at broker while strategy SELL "
                        f"order remains unresolved in pending_orders. Preserving tracked position without manual-exit lock."
                    )
                    continue
                is_strat_exit, exit_source = self._verify_strategy_exit_and_source(
                    sym, pos, orderbook_orders, attributed_data
                )
                if is_strat_exit:
                    logger.info(f"✅ [RECONCILIATION] Tracked position {sym} ({contract}) confirmed closed by strategy SELL.")
                    del positions[sym]
                else:
                    prev_qty = int(pos.get("remaining_qty") or pos.get("initial_qty") or 0)
                    detected_iso = now_ist.isoformat()
                    detected_candle = self.state_mgr.state.get("last_processed_candles", {}).get(sym)
                    lock_record = {
                        "symbol": sym,
                        "contract": contract,
                        "previous_qty": prev_qty,
                        "detected_time": detected_iso,
                        "detected_candle_time": detected_candle,
                        "exit_classification": MANUAL_EXIT_CLASSIFICATION,
                        "exit_source": exit_source,
                        "status": "LOCKED",
                        "reset_observed": False,
                        "reset_candle_time": None,
                    }
                    manual_locks[sym] = lock_record
                    manual_events.append(dict(lock_record))
                    del positions[sym]
                    logger.warning(
                        f"🔒 [MANUAL SQUARE-OFF DETECTED] {sym} ({contract}) closed externally "
                        f"(Class: {MANUAL_EXIT_CLASSIFICATION}, Source: {exit_source}, PrevQty: {prev_qty}). Lock persisted."
                    )
                    send_telegram_alert(
                        f"🔒 <b>MANUAL / EXTERNAL EXIT DETECTED</b>\n"
                        f"Symbol: <code>{sym}</code> (<code>{contract}</code>)\n"
                        f"Prev Qty: {prev_qty} | Source: <code>{exit_source}</code>\n"
                        f"Classification: <code>{MANUAL_EXIT_CLASSIFICATION}</code>\n"
                        f"Re-entry locked until post-exit invalidation + fresh 1H signal."
                    )
            else:
                broker_qty = broker_active[contract]
                local_qty = int(pos.get("remaining_qty") or 0)
                attr_qty = attributed_strategy_qty.get(contract)
                attr_status = attributed_reconciled.get(contract)

                if attr_qty is not None and attr_status == "RECONCILED" and attr_qty == local_qty:
                    logger.info(
                        f"ℹ️ [ATTRIBUTED RECONCILIATION] {sym} ({contract}) strategy leg={attr_qty} matches local={local_qty} "
                        f"(broker net={broker_qty}; external leg isolated)."
                    )
                elif broker_qty != local_qty:
                    logger.error(
                        f"🚨 [AMBIGUOUS RECONCILIATION DISCREPANCY] {sym}: Local Qty ({local_qty}) != Broker Qty ({broker_qty}). Blocking fresh entries."
                    )
                    ambiguous_reasons.append("QUANTITY_MISMATCH")
                    send_telegram_alert(
                        f"⚠️ <b>AMBIGUOUS POSITION DISCREPANCY</b>\nSymbol: <code>{contract}</code>\nLocal: {local_qty} | Broker: {broker_qty}\nFresh entries blocked."
                    )

        # Step 3: Record external/other-strategy positions on universe contracts when locally flat
        active_tracked_contracts = {str(p.get("contract") or "").upper() for p in positions.values()}
        external_conflicts: Dict[str, int] = {}
        for c_sym, c_qty in broker_active.items():
            if c_sym not in active_tracked_contracts and self._contract_belongs_to_universe(c_sym):
                external_conflicts[c_sym] = c_qty
                attr_qty = attributed_strategy_qty.get(c_sym)
                if attr_qty is not None and attr_qty != 0:
                    if "UNTRACKED_STRATEGY_POSITION" not in ambiguous_reasons:
                        ambiguous_reasons.append("UNTRACKED_STRATEGY_POSITION")
                    logger.critical(
                        f"🚨 [UNTRACKED STRATEGY POSITION] OpenAlgo attributes {STRATEGY_NAME} qty {attr_qty} "
                        f"on {c_sym} (broker net={c_qty}) while local state is flat! "
                        f"Blocking fresh entries and refusing blind adoption — manual review/recovery required."
                    )
                    send_telegram_alert(
                        f"🚨 <b>UNTRACKED STRATEGY POSITION DETECTED</b>\n"
                        f"Strategy: <code>{STRATEGY_NAME}</code>\n"
                        f"Contract: <code>{c_sym}</code> | Attributed Qty: {attr_qty} | Broker Net Qty: {c_qty}\n"
                        f"Local state is flat. Fresh entries blocked until state is reconciled."
                    )
                else:
                    logger.info(
                        f"ℹ️ [EXTERNAL SAME-CONTRACT POSITION] {c_sym} has external qty {c_qty} while strategy is flat. Will not adopt, modify, or collide."
                    )
        for c_sym, c_qty in broker_negative.items():
            if c_sym not in active_tracked_contracts and self._contract_belongs_to_universe(c_sym):
                external_conflicts[c_sym] = c_qty

        is_ambiguous = len(ambiguous_reasons) > 0
        self.state_mgr.state["positions"] = positions
        self.state_mgr.state["pending_orders"] = pending_orders
        self.state_mgr.state["manual_exit_locks"] = manual_locks
        self.state_mgr.state["manual_exit_events"] = manual_events
        self.state_mgr.state["external_contract_positions"] = external_conflicts
        self.state_mgr.state["abnormal_negative_contracts"] = abnormal_negative_contracts
        self.state_mgr.state["reconciliation_ambiguous"] = is_ambiguous
        self.state_mgr.state["reconciliation_status"] = ambiguous_reasons[0] if ambiguous_reasons else "OK"
        self.state_mgr.state["last_reconciliation_time"] = now_utc_iso
        self.state_mgr.save_state()

        return {
            "status": "success",
            "active_count": len(positions),
            "ambiguous": is_ambiguous,
            "reconciliation_status": self.state_mgr.state["reconciliation_status"],
        }

    def _evaluate_manual_exit_lock(
        self,
        symbol: str,
        candle_ts_str: str,
        candle_dt: datetime,
        core_bullish_valid: Optional[bool],
        full_entry_signal: bool,
    ) -> Tuple[bool, str]:
        """
        Enforces two-phase unlock for symbol-level manual exit locks:
          1. Completed 1H candle strictly after manual exit must invalidate core Ichimoku bullish alignment.
          2. Subsequent completed 1H candle strictly after reset must generate a fresh valid Variant C signal.
        Returns: (entry_permitted: bool, reason: str)
        """
        locks = self.state_mgr.state.get("manual_exit_locks", {})
        lock = locks.get(symbol)
        if not isinstance(lock, dict) or lock.get("status") != "LOCKED":
            return True, "NO_LOCK"

        try:
            detected_dt = _to_ist_datetime(lock["detected_time"])
        except Exception:
            return False, "MANUAL_EXIT_LOCK_INVALID_TIMESTAMP"

        candle_end_dt = _candle_end_ist(candle_dt)
        detected_candle_str = lock.get("detected_candle_time")
        after_detected_candle = True
        if detected_candle_str:
            try:
                after_detected_candle = candle_dt > _to_ist_datetime(detected_candle_str)
            except Exception:
                after_detected_candle = candle_ts_str != detected_candle_str

        strictly_after_exit = (candle_end_dt > detected_dt) and after_detected_candle
        if not strictly_after_exit:
            return False, f"MANUAL_EXIT_LOCKED (candle {candle_ts_str} not strictly after exit {lock.get('detected_time')})"

        if not lock.get("reset_observed"):
            if core_bullish_valid is False:
                lock["reset_observed"] = True
                lock["reset_candle_time"] = candle_ts_str
                lock["reset_detected_at"] = get_current_ist().isoformat()
                locks[symbol] = lock
                self.state_mgr.state["manual_exit_locks"] = locks
                self.state_mgr.save_state()
                logger.info(
                    f"🔄 [MANUAL LOCK PHASE 1 RESET] {symbol}: bullish Ichimoku alignment invalidated at {candle_ts_str}. "
                    f"Awaiting fresh completed 1H signal."
                )
                return False, f"MANUAL_EXIT_LOCK_RESET_OBSERVED_AT_{candle_ts_str}"
            return False, f"MANUAL_EXIT_LOCKED (prior signal still valid / awaiting breakdown after {lock.get('detected_time')})"

        # Phase 1 already observed; require a subsequent candle strictly after reset with a fresh valid signal
        reset_candle_str = lock.get("reset_candle_time")
        if reset_candle_str:
            try:
                if candle_dt <= _to_ist_datetime(reset_candle_str):
                    return False, f"MANUAL_EXIT_LOCKED_SAME_OR_PRE_RESET_CANDLE ({candle_ts_str})"
            except Exception:
                if candle_ts_str == reset_candle_str:
                    return False, f"MANUAL_EXIT_LOCKED_SAME_RESET_CANDLE ({candle_ts_str})"

        if not full_entry_signal:
            return False, "MANUAL_EXIT_LOCKED_AWAITING_FRESH_SIGNAL"

        # Phase 2 satisfied: clear lock and record clearance event
        cleared_record = dict(lock)
        cleared_record["status"] = "CLEARED"
        cleared_record["cleared_at"] = get_current_ist().isoformat()
        cleared_record["cleared_candle_time"] = candle_ts_str
        events = self.state_mgr.state.get("manual_exit_events", [])
        events.append(cleared_record)
        self.state_mgr.state["manual_exit_events"] = events
        del locks[symbol]
        self.state_mgr.state["manual_exit_locks"] = locks
        self.state_mgr.save_state()
        logger.info(f"🔓 [MANUAL LOCK CLEARED] {symbol}: fresh completed 1H Variant C signal confirmed at {candle_ts_str}.")
        return True, "MANUAL_EXIT_LOCK_CLEARED_FRESH_SIGNAL"

    def evaluate_symbol(self, symbol: str):
        """Processes completed 1H candle and executes Frozen V4 Variant C logic."""
        if self.check_kill_switch():
            return

        positions = self.state_mgr.state.get("positions", {})
        pos = positions.get(symbol)
        contract_info = self.resolve_contract(symbol)

        # Fail closed on contract resolution for fresh entries, but allow existing positions to manage exits using stored contract
        if not pos and (not contract_info or not contract_info.get("contract")):
            logger.warning(f"⚠️ Cannot evaluate fresh entry for {symbol}: Active contract resolution failed.")
            return

        contract = (contract_info.get("contract") if contract_info else None) or (pos.get("contract") if pos else None)
        if not contract:
            return
        lot_size = int(contract_info.get("lot_size", 0)) if contract_info else int(pos.get("initial_qty", 0))
        tick_sz = float(contract_info.get("tick_size", TICK_SIZE)) if contract_info else TICK_SIZE
        total_qty = lot_size * self.lots

        if not pos:
            ext_conflicts = self.state_mgr.state.get("external_contract_positions", {})
            if contract.upper() in ext_conflicts and ext_conflicts[contract.upper()] != 0:
                logger.warning(
                    f"⚠️ [EXTERNAL POSITION CONFLICT] Skipping {symbol} ({contract}): broker holds external qty {ext_conflicts[contract.upper()]}."
                )
                return

        df = self.fetch_historical_candles(symbol)
        if df is None or len(df) < 55:
            return

        df_calc = compute_ichimoku_and_atr(df)
        last_bar = df_calc.iloc[-1]
        prev_bar = df_calc.iloc[-2]
        candle_dt = _to_ist_datetime(df_calc.index[-1])
        completed_candle_time = str(df_calc.index[-1])

        last_processed = self.state_mgr.state.get("last_processed_candles", {})
        if last_processed.get(symbol) == completed_candle_time:
            return

        cur_close = float(last_bar["close"])
        cur_high = float(last_bar["high"])
        cur_low = float(last_bar["low"])
        cur_atr = float(last_bar["atr14"])
        cur_kijun = float(last_bar["kijun"])

        # ----------------------------------------------------------------------
        # A. POSITION RISK & EXIT EVALUATION (VARIANT C ARCHITECTURE)
        # ----------------------------------------------------------------------
        if pos:
            pos_contract = str(pos.get("contract") or contract)
            if not np.isfinite(cur_close) or not np.isfinite(cur_high) or not np.isfinite(cur_low):
                logger.warning(f"⚠️ [FAIL-CLOSED EXIT SKIP] Non-finite OHLC for {symbol} on {completed_candle_time}.")
                return

            pos["last_ltp"] = cur_close
            entry_price = float(pos["entry_price"])
            stop_price = float(pos["stop_price"])
            target_price = float(pos["target_price"])

            exit_triggered = False
            exit_reason = ""
            exit_qty = int(pos.get("remaining_qty") or total_qty)

            # 1. Target 1 Check (+3.5 ATR / 1.75R): Retain 100% position, NO BE snap
            if not pos.get("target_banked") and cur_high >= target_price:
                logger.info(f"🎯 TARGET 1 HIT for {symbol} at ₹{target_price:,.2f} (+1.75R)! Retaining entire 1-lot position (Variant C).")
                pos["target_banked"] = True
                pos["runner_active"] = True
                self.state_mgr.save_state()

                msg = (
                    f"🎯 <b>TARGET 1 REACHED (100% RETAINED)</b>\n"
                    f"Symbol: <code>{pos_contract}</code>\n"
                    f"Entry: ₹{entry_price:,.2f} | T1 (+1.75R): ₹{target_price:,.2f}\n"
                    f"Current SL: ₹{stop_price:,.2f} | Trailing 1H Kijun organically."
                )
                send_telegram_alert(msg)

            # 2. Dynamic 1H Kijun Trailing Floor Update (guard against NaN Kijun)
            if np.isfinite(cur_kijun) and cur_kijun > 0:
                new_floor = round_to_tick(cur_kijun * 0.998, tick_sz)
                if new_floor > float(pos.get("runner_floor", 0.0)):
                    pos["runner_floor"] = new_floor
                    pos["stop_price"] = max(pos["stop_price"], new_floor)
                    self.state_mgr.save_state()

            # 3. Check Stop Loss / Trailing Kijun Floor Breach
            if cur_low <= pos["stop_price"]:
                exit_triggered = True
                exit_reason = "RUNNER_KIJUN_EXIT" if pos.get("target_banked") else "STOP_LOSS_HIT"

            elif pos.get("runner_active") and (cur_close < pos["runner_floor"] or cur_low <= pos["runner_floor"]):
                exit_triggered = True
                exit_reason = "RUNNER_KIJUN_EXIT"

            # 4. Structural Ichimoku Exit (Before Target 1)
            elif not pos.get("runner_active"):
                cloud_bot = float(last_bar["cloud_bottom"])
                tenkan = float(last_bar["tenkan"])
                kijun = float(last_bar["kijun"])
                if np.isfinite(cloud_bot) and np.isfinite(tenkan) and np.isfinite(kijun):
                    if cur_close < cloud_bot or tenkan < kijun:
                        exit_triggered = True
                        exit_reason = "ICHIMOKU_STRUCTURAL_REVERSAL"

            # Execute Exit if Triggered
            if exit_triggered:
                if self._has_unresolved_pending_order(symbol, pos_contract, action="SELL"):
                    logger.warning(
                        f"⏳ [SKIP DUPLICATE SELL] {symbol} ({pos_contract}) already has an unresolved pending SELL order."
                    )
                    return
                neg_contracts = self.state_mgr.state.get("abnormal_negative_contracts", {})
                if pos_contract.upper() in neg_contracts:
                    logger.critical(
                        f"🛑 [ABORT EXIT SELL] {symbol} ({pos_contract}) has abnormal negative broker qty "
                        f"{neg_contracts[pos_contract.upper()]}. Refusing to sell into short."
                    )
                    return
                logger.info(f"🚨 EXIT TRIGGERED for {symbol} ({exit_reason}) -> Selling {exit_qty} {pos_contract}")
                ok, order_id, fill_px, filled_qty, status_msg = self.submit_and_verify_market_order(
                    "SELL",
                    pos_contract,
                    exit_qty,
                    symbol=symbol,
                    order_meta={"exit_reason": exit_reason, "candle_time": completed_candle_time},
                )
                if ok:
                    if filled_qty <= 0:
                        logger.error(f"❌ Verified exit returned non-positive filled_qty={filled_qty} for {symbol}. Keeping position.")
                        return

                    trade_pnl = self._record_strategy_exit(
                        symbol,
                        pos,
                        fill_px if (fill_px and fill_px > 0) else cur_close,
                        filled_qty,
                        exit_reason,
                        order_id=order_id,
                        candle_time=completed_candle_time,
                    )
                    cur_daily_pnl = float(self.state_mgr.state.get("daily_pnl", 0.0))

                    if filled_qty < exit_qty:
                        remaining = exit_qty - filled_qty
                        pos["remaining_qty"] = remaining
                        pos["exit_order_id"] = order_id
                        if pos.get("partial_exit_candle") != completed_candle_time:
                            pos["partial_exit_retries"] = 0
                        pos["partial_exit_candle"] = completed_candle_time
                        pos["partial_exit_reason"] = exit_reason
                        pos["partial_exit_pending_retry"] = (status_msg == "PARTIALLY_FILLED_REMAINDER_CANCELLED")
                        positions[symbol] = pos
                        self.state_mgr.state["positions"] = positions
                        self.state_mgr.save_state()
                        logger.warning(
                            f"⚠️ [PARTIAL EXIT] {symbol} ({pos_contract}) sold {filled_qty}/{exit_qty}; remaining={remaining}."
                        )
                        send_telegram_alert(
                            f"⚠️ <b>PARTIAL EXIT EXECUTED</b>\n"
                            f"Contract: <code>{pos_contract}</code> (Sold {filled_qty}/{exit_qty}, Remaining: {remaining})\n"
                            f"Reason: {exit_reason} | Realized PnL: ₹{trade_pnl:,.2f}"
                        )
                        return

                    del positions[symbol]
                    self.state_mgr.state["positions"] = positions
                    last_processed[symbol] = completed_candle_time
                    self.state_mgr.state["last_processed_candles"] = last_processed
                    self.state_mgr.save_state()

                    actual_exit_px = fill_px if (fill_px and fill_px > 0) else cur_close
                    logger.info(f"✅ Position Closed for {symbol} at avg ₹{actual_exit_px:,.2f}. Trade PnL: ₹{trade_pnl:,.2f}")
                    msg = (
                        f"🔴 <b>POSITION CLOSED (VARIANT C)</b>\n"
                        f"Contract: <code>{pos_contract}</code> (Qty: {filled_qty})\n"
                        f"Reason: {exit_reason}\n"
                        f"Entry: ₹{entry_price:,.2f} | Exit: ₹{actual_exit_px:,.2f}\n"
                        f"Trade PnL: ₹{trade_pnl:,.2f} | Day Cumulative: ₹{cur_daily_pnl:,.2f}"
                    )
                    send_telegram_alert(msg)
                    return
                else:
                    logger.error(f"❌ Failed to verify exit order for {symbol}: {status_msg}. Keeping position in local state.")
                    send_telegram_alert(f"⚠️ <b>EXIT ORDER FAILED</b> for {symbol}: {status_msg}")
                    return

        # ----------------------------------------------------------------------
        # B. FRESH ENTRY EVALUATION (WHEN FLAT)
        # ----------------------------------------------------------------------
        if not pos:
            contract_ok, contract_reason = self.validate_contract_for_entry(symbol, contract_info)
            if not contract_ok:
                logger.warning(f"⚠️ [CONTRACT REJECTED] Skipping entry evaluation for {symbol}: {contract_reason}")
                return

            if self.state_mgr.state.get("reconciliation_ambiguous"):
                logger.warning(f"⚠️ Skipping entry evaluation for {symbol}: Positionbook reconciliation ambiguous.")
                return

            rec_status = str(self.state_mgr.state.get("reconciliation_status") or "NOT_RECONCILED").upper()
            if rec_status in {
                "API_FAILURE",
                "QUANTITY_MISMATCH",
                "ABNORMAL_NEGATIVE_QTY",
                "STATE_CORRUPT",
                "INVALID_BROKER_QTY",
                "PENDING_ORDER_UNRESOLVED",
                "UNRECONCILED_PENDING_BUY_FILL",
                "PENDING_BUY_FILLED_BUT_FLAT",
                "UNTRACKED_STRATEGY_POSITION",
            }:
                logger.warning(f"⚠️ Skipping entry evaluation for {symbol}: reconciliation_status={rec_status}.")
                return

            if bool(self.state_mgr.state.get("pending_orders")):
                logger.warning(f"⚠️ Skipping entry evaluation for {symbol}: Unresolved pending orders exist in state.")
                return

            # Extract and validate all Ichimoku / MTF / RVOL fields fail-closed
            cloud_top = float(last_bar["cloud_top"]) if "cloud_top" in last_bar else np.nan
            cur_tenkan = float(last_bar["tenkan"]) if "tenkan" in last_bar else np.nan
            prev_tenkan = float(prev_bar["tenkan"]) if "tenkan" in prev_bar else np.nan
            prev_kijun = float(prev_bar["kijun"]) if "kijun" in prev_bar else np.nan
            chikou_past = float(last_bar["chikou_past_close"]) if "chikou_past_close" in last_bar else np.nan
            d_cloud_top = float(last_bar["daily_cloud_top"]) if "daily_cloud_top" in last_bar else np.nan
            rvol = float(last_bar["rvol"]) if "rvol" in last_bar else np.nan

            core_valid = (
                np.isfinite(cur_close) and cur_close > 0
                and np.isfinite(cloud_top) and cloud_top > 0
                and np.isfinite(cur_tenkan) and cur_tenkan > 0
                and np.isfinite(cur_kijun) and cur_kijun > 0
            )
            core_bullish = (cur_close > cloud_top and cur_tenkan > cur_kijun) if core_valid else None

            mandatory_valid = (
                core_valid
                and np.isfinite(prev_tenkan) and prev_tenkan > 0
                and np.isfinite(prev_kijun) and prev_kijun > 0
                and np.isfinite(cur_atr) and cur_atr > 0
                and np.isfinite(chikou_past) and chikou_past > 0
                and np.isfinite(d_cloud_top) and d_cloud_top > 0
                and np.isfinite(rvol) and rvol >= 0
            )

            if mandatory_valid:
                c_above_kumo = cur_close > cloud_top
                tk_bull = cur_tenkan > cur_kijun
                tk_cross = tk_bull and (prev_tenkan <= prev_kijun)
                chikou_free = cur_close > chikou_past
                daily_ok = cur_close > d_cloud_top
                rvol_ok = rvol >= MIN_RVOL
                candle_ok, candle_reason, _ = evaluate_candle_quality_and_recovery(df_calc, cur_atr)
                setup_ok = (tk_cross or (c_above_kumo and tk_bull)) and c_above_kumo and tk_bull and chikou_free and daily_ok and rvol_ok
                full_entry_signal = setup_ok and candle_ok
            else:
                candle_ok = False
                candle_reason = "MANDATORY_INDICATOR_UNAVAILABLE"
                setup_ok = False
                full_entry_signal = False
                logger.warning(
                    f"⚠️ [FAIL-CLOSED SIGNAL REJECTION] {symbol} missing/invalid mandatory data "
                    f"(daily_cloud_top={d_cloud_top}, chikou_past={chikou_past}, cloud_top={cloud_top}, rvol={rvol}, atr={cur_atr})."
                )

            # Enforce manual-exit lock (advance Phase 1 reset or Phase 2 fresh-signal unlock strictly on post-exit candles)
            # Check non-signal risk gates before allowing Phase 2 unlock to proceed to BUY
            sec = SECTOR_MAP.get(symbol, "OTHER")
            active_sectors = [SECTOR_MAP.get(s, "OTHER") for s in positions.keys()]
            now_ist = get_current_ist()
            in_blackout, blackout_reason = is_within_expiry_blackout(now_ist)
            risk_gates_ok = (
                not self.check_daily_loss_limit()
                and len(positions) < self.max_active
                and active_sectors.count(sec) < MAX_PER_SECTOR
                and is_entry_allowed_time()
                and not in_blackout
            )

            lock_permitted, lock_reason = self._evaluate_manual_exit_lock(
                symbol=symbol,
                candle_ts_str=completed_candle_time,
                candle_dt=candle_dt,
                core_bullish_valid=core_bullish,
                full_entry_signal=bool(full_entry_signal and risk_gates_ok),
            )
            if not lock_permitted:
                logger.info(f"🔒 [MANUAL EXIT LOCK] Skipping entry for {symbol}: {lock_reason}")
                last_processed[symbol] = completed_candle_time
                self.state_mgr.state["last_processed_candles"] = last_processed
                self.state_mgr.save_state()
                return

            if not mandatory_valid:
                return
            if self.check_daily_loss_limit():
                return
            if len(positions) >= self.max_active:
                return
            if active_sectors.count(sec) >= MAX_PER_SECTOR:
                return
            if not is_entry_allowed_time():
                return
            if in_blackout:
                logger.debug(f"Skipping {symbol}: {blackout_reason}")
                return

            if full_entry_signal:
                logger.info(f"⚡ BUY SIGNAL CONFIRMED for {symbol} ({contract}) on completed 1H bar at ₹{cur_close:,.2f} (RVOL: {rvol:.2f})")
                ok, order_id, fill_px, filled_qty, status_msg = self.submit_and_verify_market_order(
                    "BUY",
                    contract,
                    total_qty,
                    symbol=symbol,
                    order_meta={"atr": cur_atr, "tick_size": tick_sz, "sector": sec, "candle_time": completed_candle_time},
                )

                if ok:
                    if filled_qty <= 0:
                        logger.error(f"❌ BUY order {order_id} reported ok with filled_qty={filled_qty}. Refusing position creation.")
                        return
                    actual_entry_px = fill_px if (fill_px and fill_px > 0) else cur_close
                    entry_atr = cur_atr if cur_atr > 0 else (actual_entry_px * 0.015)
                    stop_price = round_to_tick(actual_entry_px - (STOP_LOSS_ATR_MULT * entry_atr), tick_sz)
                    target_price = round_to_tick(actual_entry_px + (PROFIT_TARGET_ATR_MULT * entry_atr), tick_sz)

                    positions[symbol] = {
                        "contract": contract,
                        "entry_time": datetime.now(timezone.utc).isoformat(),
                        "entry_price": actual_entry_px,
                        "stop_price": stop_price,
                        "target_price": target_price,
                        "initial_qty": filled_qty,
                        "remaining_qty": filled_qty,
                        "target_banked": False,
                        "runner_active": False,
                        "runner_floor": stop_price,
                        "sector": sec,
                        "order_id": order_id
                    }
                    self.state_mgr.state["positions"] = positions
                    last_processed[symbol] = completed_candle_time
                    self.state_mgr.state["last_processed_candles"] = last_processed
                    self.state_mgr.save_state()

                    msg = (
                        f"🟢 <b>LONG ENTRY CONFIRMED (VARIANT C)</b>\n"
                        f"Contract: <code>{contract}</code> (Qty: {filled_qty})\n"
                        f"Entry Price: ₹{actual_entry_px:,.2f}\n"
                        f"Initial SL (2.0x ATR): ₹{stop_price:,.2f}\n"
                        f"Target 1 (+1.75R): ₹{target_price:,.2f} (100% Retained)\n"
                        f"RVOL: {rvol:.2f} | Sector: {sec}"
                    )
                    send_telegram_alert(msg)
                else:
                    logger.error(f"❌ BUY order failed broker verification for {symbol}: {status_msg}")
                    send_telegram_alert(f"⚠️ <b>BUY ORDER FAILED</b> for {symbol}: {status_msg}")
            elif setup_ok and not candle_ok:
                logger.info(f"🚫 [CANDLE QUALITY FILTER] Setup filtered for {symbol} ({contract}) at ₹{cur_close:,.2f}: {candle_reason}")

        last_processed[symbol] = completed_candle_time
        self.state_mgr.state["last_processed_candles"] = last_processed
        self.state_mgr.save_state()

    def _retry_pending_partial_exits(self):
        """
        Safely retries remaining quantity from a confirmed PARTIALLY_FILLED_REMAINDER_CANCELLED exit
        at most once per triggered candle, only after broker positionbook reconciliation confirms
        the remaining net quantity and zero unresolved pending SELL orders exist.
        """
        positions = self.state_mgr.state.get("positions", {})
        candidates = [
            sym for sym, pos in list(positions.items())
            if isinstance(pos, dict)
            and pos.get("partial_exit_pending_retry")
            and int(pos.get("remaining_qty") or 0) > 0
            and int(pos.get("partial_exit_retries") or 0) < 1
        ]
        if not candidates:
            return

        rec = self.reconcile_positionbook()
        if rec.get("status") != "success" or rec.get("ambiguous"):
            logger.warning(
                f"⚠️ [DEFERRED PARTIAL EXIT RETRY] Skipping retry because reconciliation is {rec.get('reconciliation_status', 'AMBIGUOUS')}."
            )
            return

        positions = self.state_mgr.state.get("positions", {})
        for sym in candidates:
            if not self.is_running or self.check_kill_switch():
                break
            pos = positions.get(sym)
            if not pos:
                continue
            pos_contract = str(pos.get("contract") or "").strip().upper()
            retry_qty = int(pos.get("remaining_qty") or 0)
            if retry_qty <= 0 or not pos_contract:
                continue
            if self._has_unresolved_pending_order(sym, pos_contract, action="SELL"):
                continue
            if pos_contract in self.state_mgr.state.get("abnormal_negative_contracts", {}):
                continue

            exit_reason = pos.get("partial_exit_reason") or "PARTIAL_EXIT_REMAINDER_RETRY"
            candle_time = pos.get("partial_exit_candle")
            # Persist attempt counter BEFORE submitting order to prevent duplicate retries
            pos["partial_exit_pending_retry"] = False
            pos["partial_exit_retries"] = int(pos.get("partial_exit_retries") or 0) + 1
            self.state_mgr.state["positions"] = positions
            self.state_mgr.save_state()

            logger.info(f"🔄 [BOUNDED PARTIAL EXIT RETRY] Selling remaining {retry_qty} {pos_contract} ({exit_reason})")
            ok, order_id, fill_px, filled_qty, status_msg = self.submit_and_verify_market_order(
                "SELL",
                pos_contract,
                retry_qty,
                symbol=sym,
                order_meta={"exit_reason": exit_reason, "candle_time": candle_time},
            )
            if ok and filled_qty > 0:
                ref_px = fill_px if (fill_px and fill_px > 0) else float(pos.get("last_ltp") or pos.get("entry_price") or 0.0)
                trade_pnl = self._record_strategy_exit(
                    sym,
                    pos,
                    ref_px,
                    filled_qty,
                    exit_reason,
                    order_id=order_id,
                    candle_time=candle_time,
                )
                if filled_qty >= retry_qty:
                    del positions[sym]
                    if candle_time:
                        lp = self.state_mgr.state.get("last_processed_candles", {})
                        lp[sym] = candle_time
                        self.state_mgr.state["last_processed_candles"] = lp
                    logger.info(f"✅ [PARTIAL EXIT RETRY COMPLETE] {sym} ({pos_contract}) closed remaining {filled_qty}. PnL: ₹{trade_pnl:,.2f}")
                else:
                    pos["remaining_qty"] = retry_qty - filled_qty
                    pos["exit_order_id"] = order_id
                    logger.warning(
                        f"⚠️ [PARTIAL EXIT RETRY STILL PARTIAL] {sym} sold {filled_qty}/{retry_qty}; remaining={pos['remaining_qty']}."
                    )
                self.state_mgr.state["positions"] = positions
                self.state_mgr.save_state()
            else:
                logger.error(f"❌ Bounded partial exit retry failed for {sym} ({pos_contract}): {status_msg}")

    def scan_universe(self, skip_reconcile: bool = False):
        """Scans the Golden Champions with pre-reconciliation and sequential evaluation."""
        if self.check_kill_switch():
            return
        if self._is_paper_mode_required():
            mode_ok, mode_info = self.verify_paper_mode()
            if not mode_ok:
                logger.critical(
                    f"🛑 [PAPER GUARD] Aborting scan_universe — OpenAlgo mode is '{mode_info}', analyze/paper mode required."
                )
                self.write_heartbeat(status="BLOCKED", current_action=f"PAPER_GUARD_{mode_info}")
                return

        now_ist = get_current_ist()
        logger.info(f"🔎 Scanning Golden Champions Universe ({len(self.symbols)} symbols) at {now_ist.strftime('%H:%M:%S IST')}...")
        self.write_heartbeat(status="ACTIVE", current_action="SCANNING")

        if not skip_reconcile:
            self.reconcile_positionbook()

        # Sequential scan strictly prevents race conditions on MAX_ACTIVE_POSITIONS and sector limits
        for sym in self.symbols:
            if not self.is_running or self.check_kill_switch():
                break
            self.evaluate_symbol(sym)
            time.sleep(ORDER_PACING_DELAY_SEC)

        if self.is_running and not self.check_kill_switch():
            self._retry_pending_partial_exits()

        self.state_mgr.state["last_scan_time"] = now_ist.isoformat()
        self.state_mgr.save_state()
        self.write_heartbeat(status="ACTIVE", current_action="IDLE")
        active_count = len(self.state_mgr.state.get("positions", {}))
        logger.info(f"✅ [SCAN COMPLETE] Active Positions: {active_count}/{self.max_active}")

    def run(self):
        def _sig_handler(sig, frame):
            logger.info(f"\n[!] Signal {sig} received. Gracefully stopping Ichimoku equity engine...")
            self.is_running = False

        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)

        logger.info("🟢 Starting Live Execution Loop (Variant C)...")
        if not self.check_openalgo_connection():
            logger.error("🛑 Cannot establish initial connection to OpenAlgo host. Halting startup.")
            return
        mode_ok, mode_info = self.verify_paper_mode()
        if self._is_paper_mode_required():
            if not mode_ok:
                logger.critical(
                    f"🛑 [PAPER GUARD] Startup blocked — OpenAlgo mode is '{mode_info}', analyze/paper mode required."
                )
                return
            logger.info("✅ OpenAlgo server mode confirmed: ANALYZE (PAPER)")
        else:
            logger.info(f"ℹ️ OpenAlgo server execution mode: {mode_info.upper()} (server-controlled routing)")

        self.pre_resolve_contracts()
        self.reconcile_positionbook()
        startup_scan_pending = True
        startup_reconciled = True

        while self.is_running:
            try:
                if self.check_kill_switch():
                    logger.critical("🛑 Kill switch detected. Halting loop.")
                    break

                now = get_current_ist()
                is_active, reason = is_nfo_trading_time(now)

                if is_active:
                    m = now.hour * 60 + now.minute
                    if not startup_scan_pending and m < 9 * 60 + 17:
                        sleep_sec = get_seconds_to_next_candle_boundary(now, buffer_seconds=2)
                        logger.info(f"⏳ Market open. Waiting for 09:17 IST morning settling boundary in {sleep_sec:.0f}s...")
                        wait_time = min(sleep_sec, 30)
                        sleep_start = time.time()
                        while self.is_running and (time.time() - sleep_start < wait_time):
                            time.sleep(1)
                        continue

                    self.scan_universe(skip_reconcile=startup_reconciled)
                    startup_reconciled = False
                    startup_scan_pending = False
                    post_scan_now = get_current_ist()
                    sleep_sec = get_seconds_to_next_candle_boundary(post_scan_now, buffer_seconds=3)
                    logger.info(f"⏳ Next candle boundary in {sleep_sec:.1f}s. Sleeping...")
                    sleep_start = time.time()
                    while self.is_running and (time.time() - sleep_start < sleep_sec):
                        time.sleep(1)
                else:
                    startup_reconciled = False
                    self.write_heartbeat(status="STANDBY", current_action=reason)
                    sleep_sec = get_seconds_to_next_candle_boundary(now, buffer_seconds=5)
                    logger.info(f"💤 Market closed ({reason}). Sleeping {sleep_sec:.0f}s...")
                    wait_time = min(sleep_sec, 300)
                    sleep_start = time.time()
                    while self.is_running and (time.time() - sleep_start < wait_time):
                        time.sleep(1)

            except KeyboardInterrupt:
                logger.info("🛑 Keyboard interrupt received. Exiting...")
                self.is_running = False
                break
            except Exception as e:
                logger.error(f"Unexpected error in main loop: {e}", exc_info=True)
                time.sleep(10)


def main():
    parser = argparse.ArgumentParser(description="NFO Ichimoku Variant C Live Trading Engine")
    parser.add_argument("--run-once", action="store_true", help="Execute single scan cycle and exit")
    parser.add_argument("--lots", type=int, default=LOTS, help="Lots to trade per symbol")
    parser.add_argument("--max-active", type=int, default=MAX_ACTIVE_POSITIONS, help="Maximum concurrent active positions")
    args = parser.parse_args()

    engine = IchimokuEquityEngine(lots=args.lots, max_active=args.max_active)
    if args.run_once:
        engine.scan_universe()
    else:
        acquire_single_instance_lock("ichimoku_equity")
        engine.run()


if __name__ == "__main__":
    main()
