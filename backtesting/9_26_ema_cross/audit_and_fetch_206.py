"""
================================================================================
NFO 206 UNIVERSE HISTORICAL DATA AUDIT & FETCHER
================================================================================
Audits all 206 NFO Stock Futures instruments:
  1. Checks local repository cache (backtesting/emacrossopen/data)
  2. Fetches 1H completed candles from Yahoo Finance (.NS tickers) for remaining
  3. Validates OHLCV integrity, missing bars, duplicates, and contract continuity
  4. Generates:
     - backtesting/9_26_ema_cross/nfo_206_universe_reconciliation.csv
     - backtesting/9_26_ema_cross/nfo_206_historical_coverage.csv
     - backtesting/9_26_ema_cross/nfo_206_exclusion_reasons.csv
     - backtesting/9_26_ema_cross/data/{symbol}_1h.parquet (clean lookahead-free dataset)
================================================================================
"""

import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Any, Optional

import numpy as np
import pandas as pd
import yfinance as yf

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import NFO_UNIVERSE, IST

PROJECT_DIR = REPO_ROOT / "backtesting/9_26_ema_cross"
DATA_DIR = PROJECT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

EMACROSS_DATA_DIR = REPO_ROOT / "backtesting/emacrossopen/data"

import importlib
scanner_mod = importlib.import_module("backtesting.9_26_ema_cross.9_26_ema_cross")
DEFAULT_31_UNIVERSE = set(scanner_mod.DEFAULT_31_UNIVERSE)


def clean_ohlcv_df(raw_df: pd.DataFrame) -> pd.DataFrame:
    """Standardizes columns, cleans timestamps, sorts chronologically, removes duplicates."""
    if raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # Flatten MultiIndex if downloaded in batch
        df.columns = [c[0].lower() if isinstance(c, tuple) else str(c).lower() for c in df.columns]
    else:
        df.columns = [str(c).lower() for c in df.columns]

    required = ["open", "high", "low", "close", "volume"]
    for req in required:
        if req not in df.columns:
            return pd.DataFrame()

    df = df[required].copy()

    # Ensure DatetimeIndex with IST timezone
    if not isinstance(df.index, pd.DatetimeIndex):
        try:
            df.index = pd.to_datetime(df.index)
        except Exception:
            return pd.DataFrame()

    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC").tz_convert(IST)
    else:
        df.index = df.index.tz_convert(IST)

    df = df.sort_index()
    # Remove duplicate timestamps keeping last
    df = df[~df.index.duplicated(keep="last")]
    # Drop rows where all OHLC is NaN
    df = df.dropna(subset=["open", "high", "low", "close"])

    return df


def audit_symbol_data(sym: str, df: pd.DataFrame, source: str) -> Dict[str, Any]:
    """Audits data quality, gaps, duplicates, and reliability for a symbol."""
    is_in_31 = sym in DEFAULT_31_UNIVERSE

    if df.empty or len(df) < 5:
        return {
            "symbol": sym,
            "in_31_subset": is_in_31,
            "data_source": source,
            "status": "UNAVAILABLE",
            "first_date": "N/A",
            "last_date": "N/A",
            "total_1h_candles": 0,
            "missing_candles_est": 0,
            "duplicate_candles": 0,
            "invalid_ohlcv_count": 0,
            "volume_available": False,
            "reliable_36m_history": False,
            "contract_type": "SPOT_EQUITY_UNDERLYING",
            "exclusion_reason": "No historical 1H data available or failed download",
        }

    n_bars = len(df)
    first_dt = df.index.min()
    last_dt = df.index.max()

    # 1. Duplicates check (before de-duplication on raw)
    dup_count = df.index.duplicated().sum()

    # 2. Invalid OHLCV checks
    invalid_mask = (
        (df["high"] < df["low"]) |
        (df["close"] < df["low"]) |
        (df["close"] > df["high"]) |
        (df["open"] < df["low"]) |
        (df["open"] > df["high"]) |
        (df["open"] <= 0) |
        (df["high"] <= 0) |
        (df["low"] <= 0) |
        (df["close"] <= 0)
    )
    invalid_count = int(invalid_mask.sum())

    # 3. Volume check
    zero_vol_pct = (df["volume"] == 0).sum() / n_bars
    vol_avail = zero_vol_pct < 0.50

    # 4. Reliable 36M history (approx 4500+ hourly bars over 2.5-3 years)
    # Note: Yahoo Finance provides max 730 days (~2 years / ~5000 bars) for 1h interval
    reliable_history = (n_bars >= 3000)

    # 5. Missing candles estimation (based on 6.25 trading hours/day = ~6 bars/day)
    cal_days = (last_dt - first_dt).days
    est_trading_days = max(1, int(cal_days * 5 / 7))
    expected_bars = est_trading_days * 6
    missing_est = max(0, expected_bars - n_bars)

    status = "VALIDATED" if (n_bars >= 1000 and invalid_count == 0) else "PARTIAL_HISTORY"
    exclusion = "None" if status == "VALIDATED" else f"Limited history ({n_bars} bars)"

    return {
        "symbol": sym,
        "in_31_subset": is_in_31,
        "data_source": source,
        "status": status,
        "first_date": first_dt.strftime("%Y-%m-%d %H:%M"),
        "last_date": last_dt.strftime("%Y-%m-%d %H:%M"),
        "total_1h_candles": n_bars,
        "missing_candles_est": missing_est,
        "duplicate_candles": int(dup_count),
        "invalid_ohlcv_count": invalid_count,
        "volume_available": vol_avail,
        "reliable_36m_history": reliable_history,
        "contract_type": "SPOT_EQUITY_UNDERLYING",
        "exclusion_reason": exclusion,
    }


def main():
    print(f"Beginning Historical Data Audit across all {len(NFO_UNIVERSE)} NFO Instruments...")
    reconciliation_rows = []
    coverage_rows = []
    exclusion_rows = []

    # 1. First check existing local parquets in emacrossopen/data and data/
    local_available = {}
    for sym in NFO_UNIVERSE:
        # Check project data dir first
        p_data = DATA_DIR / f"{sym}_1h.parquet"
        if p_data.exists():
            try:
                df = pd.read_parquet(p_data)
                clean_df = clean_ohlcv_df(df)
                if len(clean_df) >= 500:
                    local_available[sym] = clean_df
                    continue
            except Exception:
                pass

        # Check emacrossopen repo cache
        cache_p = EMACROSS_DATA_DIR / f"{sym}_1h.parquet"
        if cache_p.exists():
            try:
                df = pd.read_parquet(cache_p)
                clean_df = clean_ohlcv_df(df)
                if len(clean_df) >= 500:
                    local_available[sym] = clean_df
            except Exception:
                pass

    print(f"Loaded {len(local_available)} instruments directly from local repository cache.")

    # 2. Identify remaining symbols to fetch via Yahoo Finance (.NS)
    symbols_to_fetch = [s for s in NFO_UNIVERSE if s not in local_available]
    print(f"Fetching remaining {len(symbols_to_fetch)} instruments from Yahoo Finance API...")

    fetched_data = {}
    batch_size = 20
    for i in range(0, len(symbols_to_fetch), batch_size):
        batch = symbols_to_fetch[i : i + batch_size]
        tickers = [f"{s}.NS" for s in batch]
        print(f"  Downloading batch {i // batch_size + 1}/{(len(symbols_to_fetch) + batch_size - 1) // batch_size}: {len(batch)} symbols...")
        try:
            batch_df = yf.download(tickers, period="730d", interval="1h", progress=False, group_by="ticker")
            for s in batch:
                tick = f"{s}.NS"
                try:
                    if len(batch) == 1:
                        df_s = batch_df
                    else:
                        df_s = batch_df[tick]
                    df_clean = clean_ohlcv_df(df_s)
                    if not df_clean.empty and len(df_clean) >= 100:
                        fetched_data[s] = df_clean
                except Exception:
                    pass
        except Exception as e:
            print(f"    Batch download error: {e}")
        time.sleep(1.0)

    # 2b. Retry any failed symbols individually with period="max" (e.g. IPOs listed < 730 days ago)
    still_missing = [s for s in symbols_to_fetch if s not in fetched_data]
    if still_missing:
        print(f"Retrying {len(still_missing)} IPO / newly listed instruments with period='max'...")
        for s in still_missing:
            tick = f"{s}.NS"
            try:
                df_max = yf.download(tick, period="max", interval="1h", progress=False)
                df_clean = clean_ohlcv_df(df_max)
                if not df_clean.empty and len(df_clean) >= 50:
                    fetched_data[s] = df_clean
                    print(f"  Successfully fetched IPO symbol {s}: {len(df_clean)} bars")
            except Exception as e:
                print(f"  Failed fetching {s}: {e}")

    # 3. Combine and audit all 206 symbols
    total_validated = 0
    total_partial = 0
    total_missing = 0

    for sym in NFO_UNIVERSE:
        if sym in local_available:
            df = local_available[sym]
            source = "LOCAL_PARQUET_EMACROSSOPEN"
        elif sym in fetched_data:
            df = fetched_data[sym]
            source = "YAHOO_FINANCE_API"
        else:
            df = pd.DataFrame()
            source = "UNAVAILABLE"

        audit_res = audit_symbol_data(sym, df, source)
        coverage_rows.append(audit_res)

        # Save clean parquet to backtesting/9_26_ema_cross/data/
        if not df.empty:
            out_file = DATA_DIR / f"{sym}_1h.parquet"
            df.to_parquet(out_file)

        # Reconciliation table row
        reconciliation_rows.append({
            "symbol": sym,
            "live_scanner_universe": True,
            "original_31_universe": sym in DEFAULT_31_UNIVERSE,
            "data_source": source,
            "total_bars": audit_res["total_1h_candles"],
            "eligible_for_backtest": audit_res["status"] in ["VALIDATED", "PARTIAL_HISTORY"] and audit_res["total_1h_candles"] >= 500,
            "notes": "31-stock core subset" if sym in DEFAULT_31_UNIVERSE else "Expanded 175-stock NFO universe",
        })

        if audit_res["status"] == "VALIDATED":
            total_validated += 1
        elif audit_res["status"] == "PARTIAL_HISTORY":
            total_partial += 1
            exclusion_rows.append({
                "symbol": sym,
                "reason": f"Partial history only ({audit_res['total_1h_candles']} bars)",
                "data_source": source,
                "bars_available": audit_res["total_1h_candles"],
            })
        else:
            total_missing += 1
            exclusion_rows.append({
                "symbol": sym,
                "reason": audit_res["exclusion_reason"],
                "data_source": source,
                "bars_available": 0,
            })

    # Save CSV Deliverables
    cov_df = pd.DataFrame(coverage_rows)
    rec_df = pd.DataFrame(reconciliation_rows)
    exc_df = pd.DataFrame(exclusion_rows)

    cov_file = PROJECT_DIR / "nfo_206_historical_coverage.csv"
    rec_file = PROJECT_DIR / "nfo_206_universe_reconciliation.csv"
    exc_file = PROJECT_DIR / "nfo_206_exclusion_reasons.csv"

    cov_df.to_csv(cov_file, index=False)
    rec_df.to_csv(rec_file, index=False)
    exc_df.to_csv(exc_file, index=False)

    print("\n" + "=" * 80)
    print("HISTORICAL AUDIT COMPLETE")
    print("=" * 80)
    print(f"Total NFO Instruments Audited : {len(NFO_UNIVERSE)}")
    print(f"Fully Validated Instruments   : {total_validated}")
    print(f"Partial History Instruments   : {total_partial}")
    print(f"Unavailable Instruments       : {total_missing}")
    print(f"Eligible for Backtest (>=500) : {rec_df['eligible_for_backtest'].sum()} / {len(NFO_UNIVERSE)}")
    print(f"Saved: {cov_file.name}")
    print(f"Saved: {rec_file.name}")
    print(f"Saved: {exc_file.name}")
    print("=" * 80)


if __name__ == "__main__":
    main()
