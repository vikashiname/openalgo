"""
================================================================================
9_26_EMA_CROSS — Independent NFO Stock Futures Scanner V1.0
================================================================================
Project Path        : backtesting/9_26_ema_cross/
Strategy Identifier : 9_26_EMA_CROSS
Version             : 1.0.0
Execution Mode      : SCANNER_ONLY / PAPER ONLY (LIVE ORDERS STRICTLY PROHIBITED)

Architecture Overview:
  1. Timeframe: Strictly 1-Hour (1H) completed candles.
  2. Indicator Parameters:
     - Fast EMA: 9
     - Slow EMA: 26
     - MACD Fast: 12, MACD Slow: 26, MACD Signal: 9
     - Volume SMA: 20-period rolling average of prior volume
     - Prior Candle RVOL: >= 0.80
     - Daily Macro Regime: Daily Close > Daily 50 EMA (Lookahead-Free)
  3. Crossover & Confirmation Rules:
     - Bullish EMA 9/26 Cross: prev_ema9 <= prev_ema26 AND curr_ema9 > curr_ema26
     - Bullish MACD Cross: prev_macd <= prev_signal AND curr_macd > curr_signal
     - Both crosses must occur within a maximum separation of 2 completed hourly candles.
     - Evaluated via candle indices (separation: 0, 1, or 2 candles).
     - Both sequence orders supported (SAME_CANDLE, EMA_THEN_MACD, MACD_THEN_EMA).
     - Unmatched events expire strictly after 2 completed candles.
  4. Signal Classifications:
     - BOTH CROSSES CONFIRMED (Triggers Alert)
     - WAITING FOR EMA CROSS
     - WAITING FOR MACD CROSS
     - RVOL FILTER REJECTED
     - DAILY REGIME REJECTED
     - CONFIRMATION EXPIRED
  5. Safety Guarantees:
     - Fully isolated project. No live order capabilities exist.
     - Independent configuration, atomic state persistence, heartbeat, and logging.
     - Clean separation from EMACROSS V5.0.
================================================================================
"""

import argparse
import copy
import json
import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone, time as dt_time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd
import requests

from notifier import AlertNotifier

# Set up project directories
PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent.parent


def load_env_file(env_path: Optional[Path] = None):
    """Loads environment variables from .env file if present."""
    p = env_path or (PROJECT_DIR / ".env")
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
CONFIG_PATH = PROJECT_DIR / "config.json"
STATE_PATH = PROJECT_DIR / "state.json"
HEARTBEAT_PATH = PROJECT_DIR / "heartbeat.json"
LOG_PATH = PROJECT_DIR / "9_26_ema_cross.log"

# Default 31 Liquid Stock Futures Universe
DEFAULT_31_UNIVERSE = [
    "ADANIENT", "ADANIPORTS", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE", "BHARTIARTL",
    "BPCL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "HCLTECH",
    "HDFCBANK", "HINDALCO", "ICICIBANK", "INFY", "ITC", "JINDALSTEL",
    "KOTAKBANK", "LT", "M&M", "MARUTI", "NTPC", "ONGC",
    "POWERGRID", "RELIANCE", "SBIN", "SUNPHARMA", "TATASTEEL", "TCS", "WIPRO"
]

IST = timezone(timedelta(hours=5, minutes=30))

# Configure logger
logger = logging.getLogger("9_26_EMA_CROSS")
logger.setLevel(logging.INFO)
if not logger.handlers:
    c_handler = logging.StreamHandler(sys.stdout)
    c_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    f_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    f_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(c_handler)
    logger.addHandler(f_handler)


# ==============================================================================
# 1. CONFIGURATION LOADER
# ==============================================================================
def load_config(config_file: Union[str, Path] = CONFIG_PATH) -> Dict[str, Any]:
    """Loads configuration safely with sensible defaults."""
    cfg_path = Path(config_file)
    defaults = {
        "strategy_name": "9_26_EMA_CROSS",
        "version": "1.0.0",
        "execution_mode": "SCANNER_ONLY",
        "allow_live_orders": False,
        "exchange": "NFO",
        "timeframe": "1h",
        "parameters": {
            "fast_ema_period": 9,
            "slow_ema_period": 26,
            "macd_fast_period": 12,
            "macd_slow_period": 26,
            "macd_signal_period": 9,
            "confirmation_window_candles": 2,
            "min_prior_rvol": 0.80,
            "daily_ema_period": 50,
            "rvol_sma_period": 20,
            "direction": "LONG",
        },
        "universe": {
            "name": "LIQUID_STOCK_FUTURES_31",
            "symbols": DEFAULT_31_UNIVERSE,
        },
        "runtime": {
            "poll_interval_seconds": 60,
            "api_timeout_seconds": 15,
            "api_max_retries": 3,
            "api_backoff_base_seconds": 1.5,
            "state_file": "state.json",
            "heartbeat_file": "heartbeat.json",
            "log_file": "9_26_ema_cross.log",
        },
    }

    if cfg_path.exists():
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                # Deep merge defaults
                for k, v in loaded.items():
                    if isinstance(v, dict) and k in defaults:
                        defaults[k].update(v)
                    else:
                        defaults[k] = v
        except Exception as e:
            logger.warning(f"Error reading config {cfg_path}: {e}. Using defaults.")

    return defaults


# ==============================================================================
# 2. INDICATOR & FEATURE CALCULATION ENGINE
# ==============================================================================
def calculate_indicators(
    df: pd.DataFrame,
    fast_ema: int = 9,
    slow_ema: int = 26,
    macd_fast: int = 12,
    macd_slow: int = 26,
    macd_signal: int = 9,
    rvol_sma: int = 20,
    daily_ema_period: int = 50,
) -> pd.DataFrame:
    """
    Computes technical indicators on completed 1H OHLCV dataframe:
      - EMA 9 and EMA 26
      - MACD Line (EMA 12 - EMA 26), Signal Line (EMA 9 of MACD), Histogram
      - Volume SMA 20, RVOL, Prior RVOL (Lookahead-free)
      - Daily Macro 50 EMA and Daily Close (Lookahead-free)
    """
    if df.empty or len(df) < 5:
        return df

    out = df.copy()

    # Standardize column names to lowercase
    col_map = {c: c.lower() for c in out.columns}
    out = out.rename(columns=col_map)

    required = ["open", "high", "low", "close", "volume"]
    for req in required:
        if req not in out.columns:
            raise ValueError(f"Missing required OHLCV column '{req}' in dataframe.")

    close = out["close"].astype(float)
    volume = out["volume"].astype(float)

    # 1. EMA 9 and EMA 26
    out["ema9"] = close.ewm(span=fast_ema, adjust=False).mean()
    out["ema26"] = close.ewm(span=slow_ema, adjust=False).mean()

    # 2. MACD (12, 26, 9)
    out["ema12"] = close.ewm(span=macd_fast, adjust=False).mean()
    out["ema26_macd"] = close.ewm(span=macd_slow, adjust=False).mean()
    out["macd"] = out["ema12"] - out["ema26_macd"]
    out["macd_signal"] = out["macd"].ewm(span=macd_signal, adjust=False).mean()
    out["macd_histogram"] = out["macd"] - out["macd_signal"]

    # 3. RVOL & Prior RVOL (Relative Volume vs 20-period SMA of shifted volume)
    # Using volume.shift(1) ensures the current bar's volume is compared against prior history
    vol_prior_sma = volume.shift(1).rolling(rvol_sma, min_periods=1).mean().fillna(volume)
    out["vol_sma20"] = vol_prior_sma
    out["rvol"] = np.where(vol_prior_sma > 0, volume / vol_prior_sma, 1.0)
    out["rvol_prior"] = out["rvol"].shift(1).fillna(1.0)

    # 4. Daily Macro 50 EMA (Lookahead-free)
    try:
        if isinstance(out.index, pd.DatetimeIndex):
            daily = out.resample("1D").agg({"close": "last"}).dropna()
            daily["daily_ema_50"] = daily["close"].ewm(span=daily_ema_period, adjust=False).mean()
            # Shift by 1 day so intraday bars only observe yesterday's completed daily close & EMA 50
            daily_shifted = daily.shift(1)
            date_key = out.index.normalize()
            out["daily_close"] = date_key.map(daily_shifted["close"]).ffill().bfill()
            out["daily_ema_50"] = date_key.map(daily_shifted["daily_ema_50"]).ffill().bfill()
        else:
            # Fallback for integer/non-datetime index
            out["daily_close"] = close.shift(7).bfill()
            out["daily_ema_50"] = close.ewm(span=daily_ema_period * 7, adjust=False).mean().shift(7).bfill()
    except Exception:
        out["daily_close"] = close.shift(7).bfill()
        out["daily_ema_50"] = close.ewm(span=daily_ema_period * 7, adjust=False).mean().shift(7).bfill()

    # Percentage distance from EMA 26
    out["dist_ema26_pct"] = np.where(out["ema26"] > 0, ((close - out["ema26"]) / out["ema26"]) * 100.0, 0.0)

    return out


# ==============================================================================
# 3. CROSSOVER DETECTION & CONFIRMATION ENGINE (LONG & SHORT)
# ==============================================================================
def detect_crossovers_and_signals(
    df: pd.DataFrame,
    symbol: str,
    confirmation_window: int = 2,
    min_prior_rvol: float = 0.80,
    pending_state: Optional[Dict[str, Any]] = None,
    direction: str = "LONG",
) -> Dict[str, Any]:
    """
    Scans the latest completed candles for EMA 9/26 and MACD crosses.
    Supports LONG (bullish), SHORT (bearish), or BOTH directions.
    Evaluates:
      1. Genuine EMA Crossover (Bullish: EMA9 > EMA26; Bearish: EMA9 < EMA26)
      2. Genuine MACD Crossover (Bullish: MACD > Signal; Bearish: MACD < Signal)
      3. Confirmation Window: separation in completed candle indices <= confirmation_window
      4. Prior completed candle RVOL >= min_prior_rvol
      5. Daily Regime:
         - LONG:  Daily Close > Daily EMA 50
         - SHORT: Daily Close < Daily EMA 50
    """
    if df.empty or len(df) < 5:
        return {
            "symbol": symbol,
            "status": "INSUFFICIENT_DATA",
            "classification": "INSUFFICIENT_DATA",
            "direction": "NONE",
            "alert": False,
            "details": "Dataframe has fewer than 5 rows."
        }

    n = len(df)
    curr_idx = n - 1
    curr = df.iloc[curr_idx]
    prev = df.iloc[curr_idx - 1]

    curr_time = str(df.index[curr_idx]) if isinstance(df.index, pd.DatetimeIndex) else str(curr.get("date", curr_idx))
    curr_price = float(curr["close"])
    curr_ema9 = float(curr["ema9"])
    curr_ema26 = float(curr["ema26"])
    curr_macd = float(curr["macd"])
    curr_signal = float(curr["macd_signal"])
    curr_rvol = float(curr.get("rvol", 1.0))
    prior_rvol = float(curr.get("rvol_prior", 1.0))
    daily_close = float(curr["daily_close"]) if "daily_close" in curr and pd.notna(curr["daily_close"]) else curr_price
    daily_ema50 = float(curr["daily_ema50"]) if "daily_ema50" in curr and pd.notna(curr["daily_ema50"]) else float(curr.get("daily_ema_50", 0.0))
    dist_ema26 = float(curr.get("dist_ema26_pct", 0.0))

    # Detect fresh crossovers across the recent lookback window (last 10 candles)
    lookback = min(10, n)
    recent_bull_ema = []
    recent_bull_macd = []
    recent_bear_ema = []
    recent_bear_macd = []

    for i in range(n - lookback + 1, n):
        c_bar = df.iloc[i]
        p_bar = df.iloc[i - 1]
        b_time = str(df.index[i]) if isinstance(df.index, pd.DatetimeIndex) else str(c_bar.get("date", i))

        # Bullish EMA Cross: prev_ema9 <= prev_ema26 and curr_ema9 > curr_ema26
        if float(p_bar["ema9"]) <= float(p_bar["ema26"]) and float(c_bar["ema9"]) > float(c_bar["ema26"]):
            recent_bull_ema.append({"idx": i, "time": b_time, "price": float(c_bar["close"])})

        # Bullish MACD Cross: prev_macd <= prev_signal and curr_macd > curr_signal
        if float(p_bar["macd"]) <= float(p_bar["macd_signal"]) and float(c_bar["macd"]) > float(c_bar["macd_signal"]):
            recent_bull_macd.append({"idx": i, "time": b_time, "price": float(c_bar["close"])})

        # Bearish EMA Cross: prev_ema9 >= prev_ema26 and curr_ema9 < curr_ema26
        if float(p_bar["ema9"]) >= float(p_bar["ema26"]) and float(c_bar["ema9"]) < float(c_bar["ema26"]):
            recent_bear_ema.append({"idx": i, "time": b_time, "price": float(c_bar["close"])})

        # Bearish MACD Cross: prev_macd >= prev_signal and curr_macd < curr_signal
        if float(p_bar["macd"]) >= float(p_bar["macd_signal"]) and float(c_bar["macd"]) < float(c_bar["macd_signal"]):
            recent_bear_macd.append({"idx": i, "time": b_time, "price": float(c_bar["close"])})

    # Retrieve or merge pending crosses from persistent state
    saved_pending = pending_state.get(symbol, {}) if pending_state else {}
    last_bull_ema = recent_bull_ema[-1] if recent_bull_ema else saved_pending.get("bull_ema_cross", saved_pending.get("ema_cross"))
    last_bull_macd = recent_bull_macd[-1] if recent_bull_macd else saved_pending.get("bull_macd_cross", saved_pending.get("macd_cross"))
    last_bear_ema = recent_bear_ema[-1] if recent_bear_ema else saved_pending.get("bear_ema_cross")
    last_bear_macd = recent_bear_macd[-1] if recent_bear_macd else saved_pending.get("bear_macd_cross")

    # Robust volume gate for morning opening bars & standard bars
    is_morning_bar = False
    try:
        if isinstance(df.index, pd.DatetimeIndex):
            c_time_dt = df.index[curr_idx]
            if hasattr(c_time_dt, "hour") and c_time_dt.hour == 9 and c_time_dt.minute <= 30:
                is_morning_bar = True
    except Exception:
        pass

    if is_morning_bar:
        prior_full_rvol = float(df.iloc[curr_idx - 2].get("rvol", 1.0)) if curr_idx >= 2 else prior_rvol
        rvol_pass = (curr_rvol >= min_prior_rvol) or (prior_full_rvol >= min_prior_rvol) or (prior_rvol >= min_prior_rvol)
    else:
        rvol_pass = (prior_rvol >= min_prior_rvol)
    dir_upper = direction.upper()

    eval_bull = dir_upper in ["BOTH", "LONG"]
    eval_bear = dir_upper in ["BOTH", "SHORT"]

    chosen_dir = "NONE"
    classification = "WAITING FOR SETUP"
    alert = False
    separation: Optional[int] = None
    ema_cross_time = None
    macd_cross_time = None
    new_pending: Dict[str, Any] = {}

    # 1. Evaluate Bullish Setup
    bull_confirmed = False
    bull_alert = False
    bull_sep = None
    if eval_bull and last_bull_ema is not None and last_bull_macd is not None:
        bull_sep = abs(last_bull_ema["idx"] - last_bull_macd["idx"])
        if bull_sep <= confirmation_window:
            confirming_idx = max(last_bull_ema["idx"], last_bull_macd["idx"])
            daily_regime_bull = (daily_close > daily_ema50) if daily_ema50 > 0 else True
            if daily_regime_bull and rvol_pass:
                bull_confirmed = True
                bull_alert = (confirming_idx == curr_idx)

    # 2. Evaluate Bearish Setup
    bear_confirmed = False
    bear_alert = False
    bear_sep = None
    if eval_bear and last_bear_ema is not None and last_bear_macd is not None:
        bear_sep = abs(last_bear_ema["idx"] - last_bear_macd["idx"])
        if bear_sep <= confirmation_window:
            confirming_idx = max(last_bear_ema["idx"], last_bear_macd["idx"])
            daily_regime_bear = (daily_close < daily_ema50) if daily_ema50 > 0 else True
            if daily_regime_bear and rvol_pass:
                bear_confirmed = True
                bear_alert = (confirming_idx == curr_idx)

    # Resolve Outcomes (current alerts prioritized)
    if bull_alert:
        chosen_dir = "LONG"
        classification = "BOTH CROSSES CONFIRMED"
        alert = True
        separation = bull_sep
        ema_cross_time = last_bull_ema["time"]
        macd_cross_time = last_bull_macd["time"]
    elif bear_alert:
        chosen_dir = "SHORT"
        classification = "BEARISH CROSSES CONFIRMED"
        alert = True
        separation = bear_sep
        ema_cross_time = last_bear_ema["time"]
        macd_cross_time = last_bear_macd["time"]
    elif bull_confirmed:
        chosen_dir = "LONG"
        classification = "BOTH CROSSES CONFIRMED"
        alert = False
        separation = bull_sep
        ema_cross_time = last_bull_ema["time"]
        macd_cross_time = last_bull_macd["time"]
    elif bear_confirmed:
        chosen_dir = "SHORT"
        classification = "BEARISH CROSSES CONFIRMED"
        alert = False
        separation = bear_sep
        ema_cross_time = last_bear_ema["time"]
        macd_cross_time = last_bear_macd["time"]
    else:
        # Check filter rejections or pending states
        if eval_bull and last_bull_ema and last_bull_macd and (bull_sep is not None and bull_sep <= confirmation_window):
            chosen_dir = "LONG"
            separation = bull_sep
            ema_cross_time = last_bull_ema["time"]
            macd_cross_time = last_bull_macd["time"]
            if not ((daily_close > daily_ema50) if daily_ema50 > 0 else True):
                classification = "DAILY REGIME REJECTED"
            elif not rvol_pass:
                classification = "RVOL FILTER REJECTED"
        elif eval_bear and last_bear_ema and last_bear_macd and (bear_sep is not None and bear_sep <= confirmation_window):
            chosen_dir = "SHORT"
            separation = bear_sep
            ema_cross_time = last_bear_ema["time"]
            macd_cross_time = last_bear_macd["time"]
            if not ((daily_close < daily_ema50) if daily_ema50 > 0 else True):
                classification = "DAILY REGIME REJECTED"
            elif not rvol_pass:
                classification = "RVOL FILTER REJECTED"
        elif eval_bull and last_bull_ema and not last_bull_macd and (curr_idx - last_bull_ema["idx"] <= confirmation_window):
            chosen_dir = "LONG"
            classification = "WAITING FOR MACD CROSS"
            ema_cross_time = last_bull_ema["time"]
        elif eval_bull and last_bull_macd and not last_bull_ema and (curr_idx - last_bull_macd["idx"] <= confirmation_window):
            chosen_dir = "LONG"
            classification = "WAITING FOR EMA CROSS"
            macd_cross_time = last_bull_macd["time"]
        elif eval_bear and last_bear_ema and not last_bear_macd and (curr_idx - last_bear_ema["idx"] <= confirmation_window):
            chosen_dir = "SHORT"
            classification = "WAITING FOR BEARISH MACD CROSS"
            ema_cross_time = last_bear_ema["time"]
        elif eval_bear and last_bear_macd and not last_bear_ema and (curr_idx - last_bear_macd["idx"] <= confirmation_window):
            chosen_dir = "SHORT"
            classification = "WAITING FOR BEARISH EMA CROSS"
            macd_cross_time = last_bear_macd["time"]
        else:
            if (last_bull_ema and curr_idx - last_bull_ema["idx"] > confirmation_window) or \
               (last_bull_macd and curr_idx - last_bull_macd["idx"] > confirmation_window) or \
               (last_bear_ema and curr_idx - last_bear_ema["idx"] > confirmation_window) or \
               (last_bear_macd and curr_idx - last_bear_macd["idx"] > confirmation_window):
                classification = "CONFIRMATION EXPIRED"

    # Retain active pending crosses
    if eval_bull:
        if last_bull_ema and (curr_idx - last_bull_ema["idx"] <= confirmation_window):
            new_pending["ema_cross"] = last_bull_ema
            new_pending["bull_ema_cross"] = last_bull_ema
        if last_bull_macd and (curr_idx - last_bull_macd["idx"] <= confirmation_window):
            new_pending["macd_cross"] = last_bull_macd
            new_pending["bull_macd_cross"] = last_bull_macd
    if eval_bear:
        if last_bear_ema and (curr_idx - last_bear_ema["idx"] <= confirmation_window):
            new_pending["bear_ema_cross"] = last_bear_ema
        if last_bear_macd and (curr_idx - last_bear_macd["idx"] <= confirmation_window):
            new_pending["bear_macd_cross"] = last_bear_macd

    signal_id = None
    if alert and ema_cross_time and macd_cross_time:
        signal_id = f"9_26_EMA_CROSS_V1.0_{chosen_dir}_{symbol}_{curr_time}"

    return {
        "symbol": symbol,
        "candle_time": curr_time,
        "direction": chosen_dir,
        "current_price": curr_price,
        "ema9": curr_ema9,
        "ema26": curr_ema26,
        "ema_cross_time": ema_cross_time,
        "macd": curr_macd,
        "macd_signal": curr_signal,
        "macd_cross_time": macd_cross_time,
        "rvol": curr_rvol,
        "prior_rvol": prior_rvol,
        "daily_close": daily_close,
        "daily_ema50": daily_ema50,
        "dist_ema26_pct": dist_ema26,
        "crossover_separation": separation,
        "classification": classification,
        "alert": alert,
        "signal_id": signal_id,
        "new_pending": new_pending,
    }


# ==============================================================================
# 4. PERSISTENT STATE & HEARTBEAT MANAGER
# ==============================================================================
class StateManager:
    """Manages atomic reads and writes of scanner state and watchdog heartbeat."""

    def __init__(self, state_file: Path = STATE_PATH, heartbeat_file: Path = HEARTBEAT_PATH):
        self.state_file = Path(state_file)
        self.heartbeat_file = Path(heartbeat_file)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.heartbeat_file.parent.mkdir(parents=True, exist_ok=True)

    def load_state(self) -> Dict[str, Any]:
        """Loads state safely with fallback to default state on corruption."""
        default_state = {
            "version": "1.0",
            "strategy": "9_26_EMA_CROSS",
            "last_saved_at": None,
            "last_processed_candles": {},
            "pending_crosses": {},
            "processed_signals": {},
            "sent_alerts": {},
            "last_scan_summary": {},
        }
        if not self.state_file.exists():
            return default_state

        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    return default_state
                state = json.loads(content)
                for k, v in default_state.items():
                    if k not in state:
                        state[k] = v
                return state
        except Exception as e:
            logger.error(f"Error loading state from {self.state_file}: {e}. Initializing fresh state.")
            return default_state

    def save_state(self, state: Dict[str, Any]) -> bool:
        """Atomically saves state to disk using a temporary file and replace."""
        state["last_saved_at"] = datetime.now(IST).isoformat()
        tmp_path = self.state_file.with_suffix(".json.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
            os.replace(tmp_path, self.state_file)
            return True
        except Exception as e:
            logger.error(f"Failed to atomically write state file {self.state_file}: {e}")
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            return False

    def update_heartbeat(
        self,
        status: str,
        active_symbols: int = 0,
        signals_total: int = 0,
        error_msg: Optional[str] = None,
        pid: Optional[int] = None,
    ) -> bool:
        """Atomically writes strategy heartbeat."""
        now = datetime.now(IST)
        target_pid = pid if pid is not None else (None if status == "STOPPED" else os.getpid())
        hb_data = {
            "strategy": "9_26_EMA_CROSS",
            "pid": target_pid,
            "timestamp_ist": now.strftime("%Y-%m-%d %H:%M:%S IST"),
            "timestamp_epoch": time.time(),
            "status": status,
            "mode": "SCANNER_ONLY",
            "active_symbols_scanned": active_symbols,
            "signals_detected_total": signals_total,
            "last_scan_time": now.strftime("%Y-%m-%d %H:%M:%S IST"),
            "error_message": error_msg,
        }
        tmp_path = self.heartbeat_file.with_suffix(".json.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(hb_data, f, indent=2)
            os.replace(tmp_path, self.heartbeat_file)
            return True
        except Exception as e:
            logger.error(f"Failed to update heartbeat {self.heartbeat_file}: {e}")
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
            return False


# ==============================================================================
# 5. DATA PROVIDER ADAPTER (READ-ONLY)
# ==============================================================================
def get_bar_duration(dt: datetime) -> timedelta:
    """Returns expected duration for Indian market 1H candles (15:15 candle is 15 min)."""
    if dt.hour == 15 and dt.minute >= 15:
        return timedelta(minutes=15)
    return timedelta(hours=1)


def get_completed_1h_candles(df: pd.DataFrame, now_override: Optional[datetime] = None) -> pd.DataFrame:
    """
    Filters out any currently forming/incomplete 1-hour candle.
    A regular 1H candle starting at T is completed after T + 60 minutes.
    The final session candle (15:15 -> 15:30) is completed only after 15:30.
    """
    if df.empty:
        return df

    now_ist = now_override or datetime.now(IST)
    last_idx = df.index[-1]
    if isinstance(last_idx, pd.Timestamp):
        last_dt = last_idx.to_pydatetime()
    else:
        last_dt = pd.to_datetime(last_idx).to_pydatetime()

    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=IST)
    else:
        last_dt = last_dt.astimezone(IST)

    duration = get_bar_duration(last_dt)
    if now_ist < (last_dt + duration):
        return df.iloc[:-1].copy()

    return df.copy()


class DataProvider:
    """
    Independent data provider adapter that accesses 1H OHLCV data.
    First checks local research parquets, then queries OpenAlgo REST API, then cache parquets/CSVs.
    """

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        openalgo_host: Optional[str] = None,
        openalgo_api_key: Optional[str] = None,
    ):
        self.data_dir = data_dir or (REPO_ROOT / "backtesting/emacrossopen/data")
        self.openalgo_host = openalgo_host or os.getenv("OPENALGO_HOST", "http://127.0.0.1:5000")
        self.openalgo_api_key = openalgo_api_key or os.getenv("OPENALGO_API_KEY", "")
        self.session = requests.Session()

    def get_hourly_data(self, symbol: str) -> pd.DataFrame:
        """Loads completed 1H candles for symbol."""
        # 1. Check local project data directory if present
        local_p = PROJECT_DIR / "data" / f"{symbol}_1h.parquet"
        if local_p.exists():
            try:
                df = pd.read_parquet(local_p)
                if not df.empty:
                    return self._clean_df(df)
            except Exception:
                pass

        # 2. Try OpenAlgo REST API if configured
        if self.openalgo_host and self.openalgo_api_key:
            try:
                df_api = self._fetch_openalgo_history(symbol)
                if df_api is not None and not df_api.empty and len(df_api) >= 5:
                    return self._clean_df(df_api)
            except Exception as e:
                logger.debug(f"OpenAlgo API fetch error for {symbol}: {e}")

        # 3. Check read-only repository cache
        cache_p = self.data_dir / f"{symbol}_1h.parquet"
        if cache_p.exists():
            try:
                df = pd.read_parquet(cache_p)
                if not df.empty:
                    return self._clean_df(df)
            except Exception as e:
                logger.warning(f"Error reading cache parquet for {symbol}: {e}")

        # 4. Check CSV format
        cache_csv = self.data_dir / f"{symbol}_1h.csv"
        if cache_csv.exists():
            try:
                df = pd.read_csv(cache_csv, index_col=0, parse_dates=True)
                if not df.empty:
                    return self._clean_df(df)
            except Exception as e:
                logger.warning(f"Error reading cache CSV for {symbol}: {e}")

        return pd.DataFrame()

    def _fetch_openalgo_history(self, symbol: str) -> Optional[pd.DataFrame]:
        """Queries completed 1H candles from OpenAlgo REST history endpoint with rate-limiting backoff."""
        now = datetime.now(IST)
        start_date = (now - timedelta(days=30)).strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")
        url = f"{self.openalgo_host.rstrip('/')}/api/v1/history"
        payload = {
            "apikey": self.openalgo_api_key,
            "symbol": symbol,
            "exchange": "NSE",
            "interval": "1h",
            "start_date": start_date,
            "end_date": end_date,
        }
        for attempt in range(1, 4):
            try:
                resp = self.session.post(url, json=payload, timeout=8)
                if resp.status_code == 200:
                    res_data = resp.json().get("data", [])
                    if res_data:
                        df = pd.DataFrame(res_data)
                        if "timestamp" in df.columns:
                            df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
                            df = df.set_index("datetime")
                        time.sleep(0.06)  # Paced throttle to stay safely under broker rate limits
                        return df
                    return None
                elif resp.status_code == 429:
                    time.sleep(0.5 * attempt)
                    continue
                else:
                    break
            except Exception as e:
                if attempt == 3:
                    logger.debug(f"OpenAlgo API error for {symbol}: {e}")
                time.sleep(0.2)
        return None

    @staticmethod
    def _clean_df(df: pd.DataFrame, now_override: Optional[datetime] = None) -> pd.DataFrame:
        """Standardizes dataframe columns and drops incomplete forming candle."""
        out = df.copy()
        if isinstance(out.columns, pd.MultiIndex):
            out.columns = out.columns.get_level_values(0)
        out.columns = [c.lower() for c in out.columns]

        # Ensure datetime index is sorted and timezone-aware
        if not isinstance(out.index, pd.DatetimeIndex):
            for c in ["date", "timestamp", "datetime", "time"]:
                if c in out.columns:
                    out.index = pd.to_datetime(out[c], errors="coerce")
                    break

        if isinstance(out.index, pd.DatetimeIndex):
            if out.index.tz is None:
                out.index = out.index.tz_localize(IST)
            else:
                out.index = out.index.tz_convert(IST)
            out = out.sort_index()

        # Drop incomplete forming candle if present
        out = get_completed_1h_candles(out, now_override=now_override)

        req_cols = [c for c in ["open", "high", "low", "close", "volume"] if c in out.columns]
        if req_cols:
            out = out.dropna(subset=req_cols)
        return out


# ==============================================================================
# 6. SCANNER ENGINE
# ==============================================================================
class NFO926Scanner:
    """Main independent scanner engine for 9_26_EMA_CROSS."""

    def __init__(self, config_file: Union[str, Path] = CONFIG_PATH):
        self.config = load_config(config_file)
        self.params = self.config["parameters"]
        self.universe = self.config["universe"]["symbols"]
        self.state_mgr = StateManager(
            state_file=PROJECT_DIR / self.config["runtime"].get("state_file", "state.json"),
            heartbeat_file=PROJECT_DIR / self.config["runtime"].get("heartbeat_file", "heartbeat.json"),
        )
        self.data_provider = DataProvider()
        self.notifier = AlertNotifier()
        self.state = self.state_mgr.load_state()

        # Hard Execution Lock: Strictly prohibit live or paper order execution
        if self.config.get("allow_live_orders", False) or self.config.get("execution_mode") != "SCANNER_ONLY":
            raise RuntimeError("CRITICAL HARD LOCK: Order execution is strictly PROHIBITED in 9_26_EMA_CROSS alert system!")

    def scan_symbol(self, symbol: str) -> Dict[str, Any]:
        """Runs indicator calculations and signal detection on an individual symbol."""
        raw_df = self.data_provider.get_hourly_data(symbol)
        if raw_df.empty or len(raw_df) < 5:
            return {
                "symbol": symbol,
                "candle_time": "N/A",
                "current_price": 0.0,
                "ema9": 0.0,
                "ema26": 0.0,
                "ema_cross_time": "N/A",
                "macd": 0.0,
                "macd_signal": 0.0,
                "macd_cross_time": "N/A",
                "rvol": 0.0,
                "daily_ema50": 0.0,
                "dist_ema26_pct": 0.0,
                "crossover_separation": "N/A",
                "classification": "INSUFFICIENT_DATA",
                "alert": False,
            }

        df = calculate_indicators(
            raw_df,
            fast_ema=self.params["fast_ema_period"],
            slow_ema=self.params["slow_ema_period"],
            macd_fast=self.params["macd_fast_period"],
            macd_slow=self.params["macd_slow_period"],
            macd_signal=self.params["macd_signal_period"],
            rvol_sma=self.params["rvol_sma_period"],
            daily_ema_period=self.params["daily_ema_period"],
        )

        pending = self.state.get("pending_crosses", {})
        result = detect_crossovers_and_signals(
            df=df,
            symbol=symbol,
            confirmation_window=self.params["confirmation_window_candles"],
            min_prior_rvol=self.params["min_prior_rvol"],
            pending_state=pending,
            direction=self.params.get("direction", "BOTH"),
        )

        # Update pending state in memory
        if result.get("new_pending"):
            self.state["pending_crosses"][symbol] = result["new_pending"]
        elif symbol in self.state.get("pending_crosses", {}):
            if "CONFIRMED" in result["classification"] or result["classification"] == "CONFIRMATION EXPIRED":
                self.state["pending_crosses"].pop(symbol, None)

        # Record last processed completed candle
        if result.get("candle_time") and result.get("candle_time") != "N/A":
            self.state.setdefault("last_processed_candles", {})[symbol] = result["candle_time"]

        # Handle alert delivery and persistent deduplication
        if result.get("alert"):
            dir_str = result.get("direction", "LONG")
            if dir_str == "SHORT":
                sig_id = f"9_26_EMA_CROSS_V1.0_SHORT_{symbol}_{result['candle_time']}"
            else:
                sig_id = f"9_26_EMA_CROSS_V1.0_{symbol}_{result['candle_time']}"
            result["signal_id"] = sig_id
            sent_alerts = self.state.setdefault("sent_alerts", {})

            if sig_id in sent_alerts:
                existing_alert = sent_alerts[sig_id]
                prev_channels = existing_alert.get("channels", {})
                # Retry failed Telegram delivery without sending duplicate desktop notifications
                if "FAILED" in prev_channels.get("telegram", ""):
                    logger.info(f"Retrying previously failed Telegram alert for {sig_id}...")
                    tg_text = self.notifier.format_telegram_alert(result)
                    ok_tg, msg_tg = self.notifier.send_telegram(tg_text)
                    prev_channels["telegram"] = msg_tg
                    existing_alert["last_retry_at"] = datetime.now(IST).isoformat()
                    logger.info(f"Telegram retry result for {sig_id}: {msg_tg}")
                result["alert"] = False  # Suppress duplicate alert!
            else:
                # Dispatch fresh notification across all enabled channels
                delivery_status = self.notifier.notify(result)
                sent_alerts[sig_id] = {
                    "strategy_version": "1.0.0",
                    "symbol": symbol,
                    "direction": dir_str,
                    "candle_time": result["candle_time"],
                    "price": result["current_price"],
                    "classification": result["classification"],
                    "timestamp_alerted": datetime.now(IST).isoformat(),
                    "channels": delivery_status,
                }
                self.state.setdefault("processed_signals", {})[sig_id] = result

        return result

    def scan_all(self) -> List[Dict[str, Any]]:
        """Scans all configured universe symbols and outputs summary table."""
        results = []
        logger.info(f"Initiating scan across {len(self.universe)} NFO Stock Futures...")

        for sym in self.universe:
            res = self.scan_symbol(sym)
            results.append(res)

        # Persist updated state atomically
        confirmed_signals = [
            f"{r['symbol']} ({r.get('direction', 'LONG')})"
            for r in results if "CONFIRMED" in r["classification"]
        ]
        self.state["last_scan_summary"] = {
            "timestamp": datetime.now(IST).isoformat(),
            "symbols_count": len(results),
            "confirmed_signals": confirmed_signals,
        }
        self.state_mgr.save_state(self.state)

        # Update heartbeat
        self.state_mgr.update_heartbeat(
            status="ACTIVE",
            active_symbols=len(self.universe),
            signals_total=len(self.state.get("processed_signals", {})),
        )

        self.display_scanner_output(results)
        return results

    @staticmethod
    def display_scanner_output(results: List[Dict[str, Any]]) -> None:
        """Formats and prints the 14-field scanner table."""
        headers = [
            "Symbol", "Candle Time", "Price", "EMA9", "EMA26", "EMA Cross",
            "MACD", "Signal", "MACD Cross", "RVOL", "Daily EMA50",
            "Dist EMA26", "Sep (Bars)", "Classification"
        ]

        print("\n" + "=" * 140)
        print("📊 9_26_EMA_CROSS — NFO STOCK FUTURES SCANNER OUTPUT (1H TIMEFRAME)")
        print("=" * 140)
        fmt = "{:<11} {:<19} {:>8} {:>8} {:>8} {:<16} {:>7} {:>7} {:<16} {:>6} {:>10} {:>10} {:>10} {:<24}"
        print(fmt.format(*headers))
        print("-" * 140)

        # For broad universe scans (>35 symbols), print action-oriented rows to keep logs concise
        if len(results) > 35:
            action_rows = [
                r for r in results
                if "CONFIRMED" in r["classification"]
                or "WAITING" in r["classification"]
                or r.get("alert")
            ]
            display_rows = action_rows if action_rows else results[:5]
        else:
            display_rows = results

        for r in display_rows:
            sym = r["symbol"]
            ctime = str(r.get("candle_time", "N/A"))[:19]
            px = f"{r.get('current_price', 0.0):.2f}"
            ema9 = f"{r.get('ema9', 0.0):.2f}"
            ema26 = f"{r.get('ema26', 0.0):.2f}"
            ema_x = str(r.get("ema_cross_time") or "None")[:16]
            macd = f"{r.get('macd', 0.0):.2f}"
            sig = f"{r.get('macd_signal', 0.0):.2f}"
            macd_x = str(r.get("macd_cross_time") or "None")[:16]
            rvol = f"{r.get('prior_rvol', 0.0):.2f}"
            d_ema50 = f"{r.get('daily_ema50', 0.0):.2f}"
            dist = f"{r.get('dist_ema26_pct', 0.0):+.2f}%"
            sep = str(r.get("crossover_separation", "-"))
            cls_name = r.get("classification", "UNKNOWN")

            # Highlighting confirmed signals
            if "CONFIRMED" in cls_name:
                icon = "🚀" if r.get("direction") == "LONG" else "🔻"
                cls_str = f"{icon} {cls_name}"
            elif "WAITING" in cls_name:
                cls_str = f"⏳ {cls_name}"
            elif "REJECTED" in cls_name:
                cls_str = f"🛑 {cls_name}"
            else:
                cls_str = cls_name

            print(fmt.format(
                sym, ctime, px, ema9, ema26, ema_x,
                macd, sig, macd_x, rvol, d_ema50,
                dist, sep, cls_str
            ))

        confirmed = [r for r in results if "CONFIRMED" in r["classification"]]
        print("=" * 140)
        print(f"Summary: Scanned {len(results)} symbols | Confirmed Signals: {len(confirmed)}")
        for c in confirmed:
            tag = "🔔 [BULLISH]" if c.get("direction") == "LONG" else "🔻 [BEARISH]"
            print(f"  {tag} ALERT TRIGGERED: {c['symbol']} @ ₹{c['current_price']:.2f} | Prior RVOL: {c['prior_rvol']:.2f} | Daily EMA50: ₹{c['daily_ema50']:.2f}")
        print("=" * 140 + "\n")

        print("=" * 140)
        confirmed = [r for r in results if r["classification"] == "BOTH CROSSES CONFIRMED"]
        print(f"Summary: Scanned {len(results)} symbols | Confirmed Signals: {len(confirmed)}")
        if confirmed:
            for c in confirmed:
                print(f"  🔔 ALERT TRIGGERED: {c['symbol']} @ ₹{c['current_price']:.2f} | Prior RVOL: {c['prior_rvol']:.2f} | Daily EMA50: ₹{c['daily_ema50']:.2f}")
        print("=" * 140 + "\n")


# ==============================================================================
# 7. OPERATIONAL CONTROLS & CLI ENTRY POINT
# ==============================================================================
def get_running_pid(heartbeat_path: Path = HEARTBEAT_PATH) -> Optional[int]:
    """Checks if scanner background daemon is currently active via PID in heartbeat."""
    if not heartbeat_path.exists():
        return None
    try:
        with open(heartbeat_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if data.get("status") == "STOPPED":
                return None
            pid = data.get("pid")
            if pid and isinstance(pid, int) and pid != os.getpid():
                try:
                    os.kill(pid, 0)
                    return pid
                except OSError:
                    return None
    except Exception:
        pass
    return None


def cmd_start(poll_interval: int = 60):
    """Starts the scanner loop as an independent background daemon."""
    pid = get_running_pid()
    if pid:
        print(f"⚠️ Scanner is already RUNNING with PID: {pid}")
        return
    script_path = str(Path(__file__).resolve())
    proc = subprocess.Popen(
        [sys.executable, script_path, "--loop", "--poll-interval", str(poll_interval)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    time.sleep(1)
    print(f"🚀 9_26_EMA_CROSS alert system started successfully in background (PID: {proc.pid})")


def cmd_stop():
    """Gracefully terminates the background scanner process."""
    pid = get_running_pid()
    if not pid:
        print("ℹ️ No active scanner process found to stop.")
        StateManager().update_heartbeat(status="STOPPED")
        return
    try:
        os.kill(pid, signal.SIGTERM)
        for _ in range(10):
            time.sleep(0.5)
            try:
                os.kill(pid, 0)
            except OSError:
                break
        else:
            os.kill(pid, signal.SIGKILL)
        print(f"🛑 9_26_EMA_CROSS alert system (PID: {pid}) stopped successfully.")
    except Exception as e:
        print(f"Error stopping process {pid}: {e}")
    StateManager().update_heartbeat(status="STOPPED")


def cmd_restart(poll_interval: int = 60):
    """Restarts the background scanner process."""
    print("Restarting 9_26_EMA_CROSS alert system...")
    cmd_stop()
    time.sleep(1)
    cmd_start(poll_interval=poll_interval)


def cmd_status():
    """Displays comprehensive operational and channel status."""
    hb_path = HEARTBEAT_PATH
    pid = get_running_pid(hb_path)
    hb_data = {}
    if hb_path.exists():
        try:
            with open(hb_path, "r", encoding="utf-8") as f:
                hb_data = json.load(f)
        except Exception:
            pass

    st_path = STATE_PATH
    st_data = {}
    if st_path.exists():
        try:
            with open(st_path, "r", encoding="utf-8") as f:
                st_data = json.load(f)
        except Exception:
            pass

    notifier = AlertNotifier()
    tg_conf = notifier.config["channels"].get("telegram", {})
    desk_conf = notifier.config["channels"].get("desktop", {})
    con_conf = notifier.config["channels"].get("console", {})

    tg_has_token = bool(tg_conf.get("bot_token") and not str(tg_conf.get("bot_token")).startswith("${"))
    tg_has_chat = bool(tg_conf.get("chat_id") and not str(tg_conf.get("chat_id")).startswith("${"))
    tg_status = "CONFIGURED (Ready)" if (tg_has_token and tg_has_chat) else "NOT CONFIGURED (Missing Token/Chat ID)"

    print("\n" + "=" * 65)
    print("📊 9_26_EMA_CROSS ALERT SYSTEM — OPERATIONAL STATUS")
    print("=" * 65)
    print(f"System State     : {'🟢 ACTIVE (RUNNING)' if pid else '🔴 STOPPED'}")
    print(f"Process PID      : {pid or 'N/A'}")
    print(f"Execution Mode   : SCANNER_ONLY / REAL-TIME ALERT (Live Orders Prohibited)")
    print(f"Last Scan Time   : {hb_data.get('last_scan_time', 'N/A')}")
    print(f"Active Universe  : {hb_data.get('active_symbols_scanned', 31)} Instruments")
    print(f"Total Sent Alerts: {len(st_data.get('sent_alerts', {}))}")
    print("\nAlert Channels:")
    print(f"  • Telegram     : {tg_status}")
    print(f"  • Desktop macOS: {'ENABLED' if desk_conf.get('enabled') else 'DISABLED'}")
    print(f"  • Console/Log  : {'ENABLED' if con_conf.get('enabled') else 'DISABLED'}")
    print("=" * 65 + "\n")


def cmd_test_alert():
    """Dispatches a mock test alert across all channels to verify delivery."""
    notifier = AlertNotifier()
    results = notifier.send_test_alert()
    print("\n" + "=" * 60)
    print("🧪 9_26_EMA_CROSS ALERT DELIVERY TEST RESULTS")
    print("=" * 60)
    for channel, status in results.items():
        icon = "✅" if status == "DELIVERED" else ("ℹ️" if status in ["NOT_CONFIGURED", "DISABLED"] else "❌")
        print(f"  {icon} {channel.capitalize():<12} : {status}")
    print("=" * 60 + "\n")


def main():
    parser = argparse.ArgumentParser(description="9_26_EMA_CROSS Real-Time NFO Stock Futures Alert System V1.0")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="Path to config.json file")
    parser.add_argument("--start", action="store_true", default=False, help="Start scanner daemon in background")
    parser.add_argument("--stop", action="store_true", default=False, help="Stop background scanner daemon")
    parser.add_argument("--restart", action="store_true", default=False, help="Restart background scanner daemon")
    parser.add_argument("--status", action="store_true", default=False, help="Display operational system and channel status")
    parser.add_argument("--test-alert", action="store_true", default=False, help="Dispatch test notification across all channels")
    parser.add_argument("--run-once", action="store_true", default=False, help="Execute single scan pass and print table")
    parser.add_argument("--loop", action="store_true", default=False, help="Run foreground scanning loop")
    parser.add_argument("--poll-interval", type=int, default=60, help="Interval in seconds between scans in loop mode")
    parser.add_argument("--symbols", default=None, help="Comma-separated custom symbols to scan")
    parser.add_argument("--test", action="store_true", default=False, help="Execute automated alert test suite and exit")
    parser.add_argument("--backtest", action="store_true", default=False, help="Execute historical scanner validation")

    args = parser.parse_args()

    if args.start:
        cmd_start(poll_interval=args.poll_interval)
        return

    if args.stop:
        cmd_stop()
        return

    if args.restart:
        cmd_restart(poll_interval=args.poll_interval)
        return

    if args.status:
        cmd_status()
        return

    if args.test_alert:
        cmd_test_alert()
        return

    if args.test:
        from tests import test_scanner, test_alert_system
        print("\n" + "=" * 60)
        print("🧪 RUNNING STRATEGY LOGIC TESTS (18 CASES)")
        print("=" * 60)
        s1 = test_scanner.run_tests()
        print("\n" + "=" * 60)
        print("🧪 RUNNING ALERT INFRASTRUCTURE TESTS (12 CASES)")
        print("=" * 60)
        s2 = test_alert_system.run_alert_tests()
        print("\n" + "=" * 60)
        print(f"📊 SUMMARY: Strategy: {'PASS' if s1 else 'FAIL'} | Alert System: {'PASS' if s2 else 'FAIL'}")
        print("=" * 60 + "\n")
        sys.exit(0 if (s1 and s2) else 1)

    if args.backtest:
        import run_historical_validation
        signals_df, meta = run_historical_validation.run_historical_scanner_validation()
        run_historical_validation.generate_backtest_report(signals_df, meta)
        logger.info(f"Historical validation report generated at {run_historical_validation.REPORT_PATH}")
        sys.exit(0)

    scanner = NFO926Scanner(config_file=args.config)
    if args.symbols:
        scanner.universe = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]

    if args.loop:
        running_pid = get_running_pid()
        if running_pid and running_pid != os.getpid():
            logger.error(f"Cannot start loop: scanner is already RUNNING with PID: {running_pid}")
            sys.exit(1)

        def _sigterm_handler(signum, frame):
            logger.info(f"Received termination signal ({signum}). Stopping scanner loop cleanly...")
            scanner.state_mgr.update_heartbeat(status="STOPPED")
            sys.exit(0)

        signal.signal(signal.SIGTERM, _sigterm_handler)
        signal.signal(signal.SIGINT, _sigterm_handler)

        logger.info(f"Starting continuous scanner loop with poll interval {args.poll_interval}s...")
        scanner.state_mgr.update_heartbeat(status="ACTIVE", active_symbols=len(scanner.universe))
        try:
            while True:
                scanner.scan_all()
                time.sleep(args.poll_interval)
        except KeyboardInterrupt:
            logger.info("Scanner stopped by user.")
            scanner.state_mgr.update_heartbeat(status="STOPPED")
    else:
        # Default behavior: run-once pass
        scanner.scan_all()


if __name__ == "__main__":
    main()
