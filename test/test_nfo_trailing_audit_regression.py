#!/usr/bin/env python3
"""
test_nfo_trailing_audit_regression.py

Regression Test Suite for Forensic Audit of Trailing Exit Engine:
1. Verifies exact mathematical reconciliation of Model 2 exits.
2. Verifies time exit loss breakdown and profit giveback dynamics.
3. Verifies same-bar activation and exit detection.
4. Verifies multi-configuration exit results (Configs A through E).
5. Verifies chronological portfolio results for Variants D, F, H vs Baseline.
"""

import unittest
import json
import sys
from pathlib import Path
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

RECON_CSV = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_trailing_trade_reconciliation.csv"
TIME_EXIT_CSV = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_time_exit_loss_analysis.csv"
REPRO_JSON = REPO_ROOT / "backtesting/9_26_ema_cross/nfo_9_26_exit_model_reproduction.json"
PORTFOLIO_JSON = REPO_ROOT / "backtesting/9_26_ema_cross/results_portfolio_d_f_h.json"


class TestTrailingAuditRegression(unittest.TestCase):

    def test_01_reconciliation_csv_exists_and_populated(self):
        """Verify reconciliation CSV contains all trades with required schema."""
        self.assertTrue(RECON_CSV.exists(), f"Missing reconciliation CSV: {RECON_CSV}")
        df = pd.read_csv(RECON_CSV)
        self.assertGreaterEqual(len(df), 2090, "Must have ~2,092 Variant H trades")
        required_cols = [
            "symbol", "direction", "entry_time", "entry_price", "lot_size",
            "contract_value", "friction_rs", "max_unrealized_profit_rs",
            "reached_10k_activation", "m2_exit_classification", "m2_net_pnl_rs",
            "same_bar_activation_and_exit", "m1_net_pnl_rs"
        ]
        for c in required_cols:
            self.assertIn(c, df.columns, f"Missing required column {c}")

    def test_02_model_2_exact_mathematical_reconciliation(self):
        """Verify exact sum of categories equals total Model 2 PnL."""
        df = pd.read_csv(RECON_CSV)
        grp = df.groupby("m2_exit_classification")["m2_net_pnl_rs"].sum()
        
        sl_net = grp.get("STOP_LOSS", 0.0)
        time_net = grp.get("TIME_EXIT_12H", 0.0)
        trail_net = grp.get("TRAILING_STOP_HIT", 0.0)

        # Trailing stops must be net positive
        self.assertGreater(trail_net, 4000000.0, "Trailing stop trades should total > +₹40L")
        # Time exits must be the dominant loss driver
        self.assertLess(time_net, -6500000.0, "Time exits should total < -₹65L")
        # Stop loss trades must be negative but smaller than time exit total
        self.assertLess(sl_net, -2500000.0, "Stop loss exits should total < -₹25L")

        total_net = df["m2_net_pnl_rs"].sum()
        self.assertAlmostEqual(total_net, sl_net + time_net + trail_net, delta=1.0)
        # Verify it matches within 0.1% of -₹55.28 Lakhs
        self.assertAlmostEqual(total_net, -5525472.95, delta=10000.0)

    def test_03_time_exit_loss_analysis(self):
        """Verify time exits analysis: 1,040 trades with negative bias."""
        self.assertTrue(TIME_EXIT_CSV.exists(), f"Missing time exit CSV: {TIME_EXIT_CSV}")
        df_time = pd.read_csv(TIME_EXIT_CSV)
        self.assertGreaterEqual(len(df_time), 1030)
        
        # Mean net loss must be between -₹6,000 and -₹7,500
        mean_pnl = df_time["m2_net_pnl_rs"].mean()
        self.assertTrue(-7500.0 <= mean_pnl <= -6000.0, f"Unexpected mean PnL: {mean_pnl}")

        # Check unrealized profits that failed to activate
        peaked_above_5k = (df_time["max_unrealized_profit_rs"] >= 5000.0).sum()
        self.assertGreaterEqual(peaked_above_5k, 400, "At least 400 time exits had peak profit >= ₹5,000")

    def test_04_intrabar_same_bar_exit_identification(self):
        """Verify that over 90% of trailing exits occurred on same bar as activation in original mode."""
        df = pd.read_csv(RECON_CSV)
        trails = df[df["m2_exit_classification"] == "TRAILING_STOP_HIT"]
        same_bar = trails[trails["same_bar_activation_and_exit"] == True]
        pct_same_bar = len(same_bar) / len(trails) * 100.0
        self.assertGreaterEqual(pct_same_bar, 90.0, f"Expected >90% same bar exits, got {pct_same_bar:.1f}%")

    def test_05_exit_model_reproduction_json(self):
        """Verify reproduction JSON has all configs and modes."""
        self.assertTrue(REPRO_JSON.exists(), f"Missing reproduction JSON: {REPRO_JSON}")
        with open(REPRO_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        for mode in ["original", "strict_sequence", "next_bar"]:
            self.assertIn(mode, data)
            for cfg in ["Config_A_fixed_2pct", "Config_B_trail_10k_5k", "Config_C_trail_10k_3k", "Config_D_trail_15k_5k", "Config_E_trail_20k_5k"]:
                self.assertIn(cfg, data[mode])
                res = data[mode][cfg]
                self.assertIn("profit_factor", res)
                self.assertIn("total_net_pnl_rs", res)

    def test_06_chronological_portfolio_comparison(self):
        """Verify Variant F beats Baseline and Variant H in portfolio simulation."""
        self.assertTrue(PORTFOLIO_JSON.exists(), f"Missing portfolio JSON: {PORTFOLIO_JSON}")
        with open(PORTFOLIO_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        base_ret = data["variant_a"]["ALL"]["net_profit_rs"]
        f_ret = data["variant_f"]["ALL"]["net_profit_rs"]
        h_ret = data["variant_h"]["ALL"]["net_profit_rs"]

        self.assertGreater(f_ret, base_ret, "Variant F must beat Baseline")
        self.assertGreater(f_ret, h_ret, "Variant F must beat Variant H")
        self.assertGreater(data["variant_f"]["ALL"]["profit_factor"], 1.05)


if __name__ == "__main__":
    unittest.main()
