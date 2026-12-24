#!/usr/bin/env python3
"""
================================================================================
BANKNIFTY HISTORICAL OPTION-CHAIN & FUTURES EXTRACTOR (2019 - 2026)
Location: backtesting/banknifty_covered_call/extract_banknifty_option_chain.py
================================================================================
Extracts, normalizes, and stores official historical BANKNIFTY Futures and Options
(both CE and PE) across all NSE Bhavcopy archives (2019-2026).
  - Handles legacy NSE format (foDDMMMYYYYbhav.csv.zip)
  - Handles modern UDiFF format (BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv.zip)
  - Retains Strike, Expiry, CE/PE, OHLC, Settle Price, Volume, Open Interest
  - Stores high-performance Parquet databases for exact empirical backtesting.
================================================================================
"""

import os
import glob
import re
import zipfile
import multiprocessing as mp
from datetime import datetime, date
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

import pandas as pd
import numpy as np

CUR_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = CUR_DIR.parents[1]
DATA_DIR = CUR_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

BHAVCOPY_DIRS = [
    WORKSPACE_ROOT / "research" / "oi" / "raw" / "bhavcopy",
    WORKSPACE_ROOT / "research" / "oi" / "raw" / "bhavcopy_2018_2021",
]


def parse_date_str(s: Any) -> Optional[date]:
    """Parses various date formats to standard date object."""
    if s is None or pd.isna(s):
        return None
    s = str(s).strip()
    for fmt in ["%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y%m%d", "%d-%b-%y"]:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def process_single_bhavcopy(zip_path_str: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Worker function to parse one bhavcopy zip and return BANKNIFTY futures & options rows."""
    zip_path = Path(zip_path_str)
    futures_records = []
    options_records = []

    try:
        with zipfile.ZipFile(zip_path) as z:
            namelist = z.namelist()
            if not namelist:
                return [], []
            with z.open(namelist[0]) as f:
                df = pd.read_csv(f, low_memory=False)
                df.columns = [c.strip() for c in df.columns]

                # 1. LEGACY NSE FORMAT (Pre-July 2024)
                if "INSTRUMENT" in df.columns:
                    if "SYMBOL" not in df.columns:
                        return [], []
                    bn = df[df["SYMBOL"] == "BANKNIFTY"]
                    if bn.empty:
                        return [], []

                    # Futures (FUTIDX)
                    futs = bn[bn["INSTRUMENT"] == "FUTIDX"]
                    for _, r in futs.iterrows():
                        tr_dt = parse_date_str(r.get("TIMESTAMP"))
                        exp_dt = parse_date_str(r.get("EXPIRY_DT"))
                        if not tr_dt or not exp_dt:
                            continue
                        futures_records.append({
                            "trade_date": tr_dt,
                            "expiry_date": exp_dt,
                            "open": float(r.get("OPEN", 0.0) or 0.0),
                            "high": float(r.get("HIGH", 0.0) or 0.0),
                            "low": float(r.get("LOW", 0.0) or 0.0),
                            "close": float(r.get("CLOSE", 0.0) or 0.0),
                            "settle_price": float(r.get("SETTLE_PR", 0.0) or 0.0),
                            "contracts": int(r.get("CONTRACTS", 0) or 0),
                            "open_interest": int(r.get("OPEN_INT", 0) or 0),
                            "val_inlakh": float(r.get("VAL_INLAKH", 0.0) or 0.0),
                        })

                    # Options (OPTIDX - both CE and PE)
                    opts = bn[bn["INSTRUMENT"] == "OPTIDX"]
                    for _, r in opts.iterrows():
                        opt_tp = str(r.get("OPTION_TYP", "")).strip().upper()
                        if opt_tp not in ("CE", "PE"):
                            continue
                        tr_dt = parse_date_str(r.get("TIMESTAMP"))
                        exp_dt = parse_date_str(r.get("EXPIRY_DT"))
                        if not tr_dt or not exp_dt:
                            continue
                        strike = float(r.get("STRIKE_PR", 0.0) or 0.0)
                        options_records.append({
                            "trade_date": tr_dt,
                            "expiry_date": exp_dt,
                            "option_type": opt_tp,
                            "strike": strike,
                            "open": float(r.get("OPEN", 0.0) or 0.0),
                            "high": float(r.get("HIGH", 0.0) or 0.0),
                            "low": float(r.get("LOW", 0.0) or 0.0),
                            "close": float(r.get("CLOSE", 0.0) or 0.0),
                            "settle_price": float(r.get("SETTLE_PR", 0.0) or 0.0),
                            "contracts": int(r.get("CONTRACTS", 0) or 0),
                            "open_interest": int(r.get("OPEN_INT", 0) or 0),
                            "val_inlakh": float(r.get("VAL_INLAKH", 0.0) or 0.0),
                        })

                # 2. NEW UDiFF NSE FORMAT (Post-July 2024)
                elif "TckrSymb" in df.columns:
                    bn = df[df["TckrSymb"] == "BANKNIFTY"]
                    if bn.empty:
                        return [], []

                    # Futures (FinInstrmTp in ['IDF', 'FUTIDX', 'FUT'])
                    futs = bn[bn["FinInstrmTp"].isin(["IDF", "FUTIDX", "FUT"])]
                    for _, r in futs.iterrows():
                        tr_dt = parse_date_str(r.get("TradDt"))
                        exp_dt = parse_date_str(r.get("XpryDt"))
                        if not tr_dt or not exp_dt:
                            continue
                        futures_records.append({
                            "trade_date": tr_dt,
                            "expiry_date": exp_dt,
                            "open": float(r.get("OpnPric", 0.0) or 0.0),
                            "high": float(r.get("HghPric", 0.0) or 0.0),
                            "low": float(r.get("LwPric", 0.0) or 0.0),
                            "close": float(r.get("ClsPric", 0.0) or 0.0),
                            "settle_price": float(r.get("SttlmPric", 0.0) or 0.0),
                            "contracts": int(r.get("TtlTradgVol", 0) or 0),
                            "open_interest": int(r.get("OpnIntrst", 0) or 0),
                            "val_inlakh": float(r.get("TtlTrfVal", 0.0) or 0.0) / 100000.0,
                        })

                    # Options (FinInstrmTp in ['IDO', 'OPTIDX', 'OPT'])
                    opts = bn[bn["FinInstrmTp"].isin(["IDO", "OPTIDX", "OPT"])]
                    for _, r in opts.iterrows():
                        opt_tp = str(r.get("OptnTp", "")).strip().upper()
                        if opt_tp not in ("CE", "PE"):
                            continue
                        tr_dt = parse_date_str(r.get("TradDt"))
                        exp_dt = parse_date_str(r.get("XpryDt"))
                        if not tr_dt or not exp_dt:
                            continue
                        strike = float(r.get("StrkPric", 0.0) or 0.0)
                        options_records.append({
                            "trade_date": tr_dt,
                            "expiry_date": exp_dt,
                            "option_type": opt_tp,
                            "strike": strike,
                            "open": float(r.get("OpnPric", 0.0) or 0.0),
                            "high": float(r.get("HghPric", 0.0) or 0.0),
                            "low": float(r.get("LwPric", 0.0) or 0.0),
                            "close": float(r.get("ClsPric", 0.0) or 0.0),
                            "settle_price": float(r.get("SttlmPric", 0.0) or 0.0),
                            "contracts": int(r.get("TtlTradgVol", 0) or 0),
                            "open_interest": int(r.get("OpnIntrst", 0) or 0),
                            "val_inlakh": float(r.get("TtlTrfVal", 0.0) or 0.0) / 100000.0,
                        })

    except Exception as e:
        print(f"[!] Warning: Error reading {zip_path.name}: {e}")
        return [], []

    return futures_records, options_records


def run_extraction():
    all_zips = []
    for b_dir in BHAVCOPY_DIRS:
        if b_dir.exists():
            zips = glob.glob(str(b_dir / "*.zip"))
            all_zips.extend(zips)
    
    # Deduplicate by filename (in case of overlap across dirs)
    seen = {}
    unique_zips = []
    for z in all_zips:
        fname = os.path.basename(z)
        if fname not in seen:
            seen[fname] = True
            unique_zips.append(z)

    unique_zips.sort()
    print(f"[*] Found {len(unique_zips)} unique Bhavcopy archives to process across:")
    for b_dir in BHAVCOPY_DIRS:
        print(f"    - {b_dir}")

    cpu_cores = max(1, mp.cpu_count() - 1)
    print(f"[*] Launching parallel extraction on {cpu_cores} worker processes...")

    all_futures = []
    all_options = []

    with mp.Pool(processes=cpu_cores) as pool:
        results = pool.map(process_single_bhavcopy, unique_zips, chunksize=20)

    for futs, opts in results:
        all_futures.extend(futs)
        all_options.extend(opts)

    print(f"\n[+] Extraction Phase Complete:")
    print(f"    Total BANKNIFTY Futures records: {len(all_futures):,}")
    print(f"    Total BANKNIFTY Options records: {len(all_options):,}")

    if not all_options:
        raise RuntimeError("No BANKNIFTY options were extracted. Check paths and inputs.")

    # Convert to DataFrames
    df_fut = pd.DataFrame(all_futures)
    df_opt = pd.DataFrame(all_options)

    # Convert dates to datetime64
    df_fut["trade_date"] = pd.to_datetime(df_fut["trade_date"])
    df_fut["expiry_date"] = pd.to_datetime(df_fut["expiry_date"])
    df_opt["trade_date"] = pd.to_datetime(df_opt["trade_date"])
    df_opt["expiry_date"] = pd.to_datetime(df_opt["expiry_date"])

    # Deduplicate and sort
    df_fut = df_fut.drop_duplicates(subset=["trade_date", "expiry_date"]).sort_values(["trade_date", "expiry_date"]).reset_index(drop=True)
    df_opt = df_opt.drop_duplicates(subset=["trade_date", "expiry_date", "option_type", "strike"]).sort_values(["trade_date", "expiry_date", "option_type", "strike"]).reset_index(drop=True)

    # Save to Parquet
    fut_path = DATA_DIR / "banknifty_futures_historical.parquet"
    opt_path = DATA_DIR / "banknifty_options_historical.parquet"

    print(f"[*] Saving optimized Parquet databases to {DATA_DIR}...")
    df_fut.to_parquet(fut_path, compression="snappy", index=False)
    df_opt.to_parquet(opt_path, compression="snappy", index=False)

    fut_mb = os.path.getsize(fut_path) / (1024 * 1024)
    opt_mb = os.path.getsize(opt_path) / (1024 * 1024)

    print(f"[✓] Saved Futures Database: {fut_path} ({fut_mb:.2f} MB, {len(df_fut):,} rows)")
    print(f"    Date span: {df_fut['trade_date'].min().date()} to {df_fut['trade_date'].max().date()}")
    print(f"[✓] Saved Options Database: {opt_path} ({opt_mb:.2f} MB, {len(df_opt):,} rows)")
    print(f"    Date span: {df_opt['trade_date'].min().date()} to {df_opt['trade_date'].max().date()}")
    print(f"    CE records: {len(df_opt[df_opt['option_type'] == 'CE']):,}")
    print(f"    PE records: {len(df_opt[df_opt['option_type'] == 'PE']):,}")


if __name__ == "__main__":
    run_extraction()
