"""
================================================================================
EXPANDED 206-INSTRUMENT UNIVERSE VERIFICATION TEST SUITE
================================================================================
Validates universe reconciliation, data coverage, lookahead protection,
aggregation integrity, and alert-only safety boundaries.
================================================================================
"""

import sys
import unittest
from pathlib import Path
import pandas as pd
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backtesting/9_26_ema_cross"))
sys.path.insert(0, str(REPO_ROOT))

from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import NFO_UNIVERSE

import importlib
scanner_mod = importlib.import_module("9_26_ema_cross")
DEFAULT_31_UNIVERSE = set(scanner_mod.DEFAULT_31_UNIVERSE)

DATA_DIR = REPO_ROOT / "backtesting/9_26_ema_cross/data"
PROJECT_DIR = REPO_ROOT / "backtesting/9_26_ema_cross"


class TestNFO206ExpansionVerification(unittest.TestCase):

    # 1. All 206 symbols discovered
    def test_01_all_206_symbols_discovered(self):
        self.assertEqual(len(NFO_UNIVERSE), 206)
        self.assertEqual(len(set(NFO_UNIVERSE)), 206)

    # 2. No silent symbol exclusions in reconciliation table
    def test_02_reconciliation_table_completeness(self):
        rec_file = PROJECT_DIR / "nfo_206_universe_reconciliation.csv"
        self.assertTrue(rec_file.exists())
        df = pd.read_csv(rec_file)
        self.assertEqual(len(df), 206)
        reconciled_symbols = set(df["symbol"])
        self.assertEqual(reconciled_symbols, set(NFO_UNIVERSE))

    # 3. 31 subset containment
    def test_03_original_31_is_strict_subset(self):
        self.assertEqual(len(DEFAULT_31_UNIVERSE), 31)
        self.assertTrue(DEFAULT_31_UNIVERSE.issubset(set(NFO_UNIVERSE)))

    # 4. Parquet data availability
    def test_04_data_availability_coverage(self):
        cov_file = PROJECT_DIR / "nfo_206_historical_coverage.csv"
        self.assertTrue(cov_file.exists())
        df = pd.read_csv(cov_file)
        self.assertEqual(len(df), 206)
        # At least 200 instruments must have >= 500 completed candles
        valid_count = (df["total_1h_candles"] >= 500).sum()
        self.assertGreaterEqual(valid_count, 200)

    # 5. OHLCV data integrity
    def test_05_ohlcv_data_integrity(self):
        # Sample test across 5 core and 5 expanded instruments
        sample_syms = list(DEFAULT_31_UNIVERSE)[:5] + [s for s in NFO_UNIVERSE if s not in DEFAULT_31_UNIVERSE][:5]
        for s in sample_syms:
            p = DATA_DIR / f"{s}_1h.parquet"
            self.assertTrue(p.exists(), f"Missing parquet for {s}")
            df = pd.read_parquet(p)
            self.assertGreater(len(df), 100)
            self.assertTrue((df["high"] >= df["low"]).all())
            self.assertTrue((df["open"] > 0).all())
            self.assertTrue((df["close"] > 0).all())

    # 6. Duplicate and missing candle handling
    def test_06_duplicate_timestamp_handling(self):
        cov_file = PROJECT_DIR / "nfo_206_historical_coverage.csv"
        df = pd.read_csv(cov_file)
        # Verify no duplicate candles persist in clean datasets
        for s in list(DEFAULT_31_UNIVERSE)[:3]:
            p = DATA_DIR / f"{s}_1h.parquet"
            if p.exists():
                df_clean = pd.read_parquet(p)
                self.assertEqual(df_clean.index.duplicated().sum(), 0)

    # 7. Explicit contract type mapping disclosure
    def test_07_contract_type_disclosure(self):
        cov_file = PROJECT_DIR / "nfo_206_historical_coverage.csv"
        df = pd.read_csv(cov_file)
        self.assertTrue((df["contract_type"] == "SPOT_EQUITY_UNDERLYING").all())

    # 8. Lookahead-free slice isolation
    def test_08_lookahead_free_slice_isolation(self):
        p = DATA_DIR / "RELIANCE_1h.parquet"
        df = pd.read_parquet(p)
        from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import calculate_indicators
        df_ind = calculate_indicators(df)
        # Bar i indicators depend only on rows <= i
        df_sub = calculate_indicators(df.iloc[:50])
        self.assertAlmostEqual(df_ind["ema9"].iloc[49], df_sub["ema9"].iloc[49], places=4)
        self.assertAlmostEqual(df_ind["macd"].iloc[49], df_sub["macd"].iloc[49], places=4)

    # 9. Baseline file hash integrity
    def test_09_baseline_file_preservation(self):
        baseline_path = REPO_ROOT / "strategies/liveonopenalgo/nfo_9_26_ema_cross_alert_baseline.py"
        self.assertTrue(baseline_path.exists())
        import hashlib
        h = hashlib.sha256(baseline_path.read_bytes()).hexdigest()
        self.assertEqual(h, "4a9d978443cc89cd6121d3e9ffde0c8a608db0b0deeec547fac7f7be6981d106")

    # 10. Alert-only safety check (zero broker execution calls)
    def test_10_alert_only_safety_boundary(self):
        strategy_path = REPO_ROOT / "strategies/liveonopenalgo/nfo_9_26_ema_cross_alert.py"
        code = strategy_path.read_text(encoding="utf-8")
        self.assertNotIn("place_order", code)
        self.assertNotIn("api/v1/orders", code)
        self.assertIn("TelegramNotifier", code)


if __name__ == "__main__":
    unittest.main()
