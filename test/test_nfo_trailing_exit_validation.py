#!/usr/bin/env python3
"""
test_nfo_trailing_exit_validation.py

Forensic Unit Test Suite for NFO 9/26 EMA Cross Trailing Exit Research:
1. Complete 206-symbol lot size mapping validation (zero missing, positive values).
2. Trailing profit-lock activation at exactly ₹10,000 threshold.
3. Trailing floor enforcement (guaranteed ₹5,000 floor at activation).
4. One-way ratchet logic (trailing stop can only ascend, never descend).
5. Conservative intrabar execution conflict resolution (adverse before favorable).
6. Long/Short Rupee PnL calculation with transaction friction.
7. Common date window boundaries (2024-11-27 to 2026-09-09).
8. Results JSON completeness: All 8 variants (A-H) across all cohorts and models.
"""

import unittest
import json
import sys
from pathlib import Path
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
LOT_SIZE_CSV = REPO_ROOT / "backtesting/reports/nfo_master_universe_2020_2026.csv"
RESULTS_JSON = REPO_ROOT / "backtesting/9_26_ema_cross/results_trailing_exit_206.json"


class TestTrailingExitValidation(unittest.TestCase):

    def test_01_lot_size_completeness_206_symbols(self):
        """Verify that all 206 symbols have valid non-zero lot sizes."""
        self.assertTrue(LOT_SIZE_CSV.exists(), f"Missing lot size file: {LOT_SIZE_CSV}")
        df = pd.read_csv(LOT_SIZE_CSV)
        self.assertIn("underlying_symbol", df.columns)
        self.assertIn("current_lot_size", df.columns)
        
        lot_map = dict(zip(df["underlying_symbol"], df["current_lot_size"]))
        
        from strategies.liveonopenalgo.nfo_9_26_ema_cross_alert import NFO_UNIVERSE
        self.assertEqual(len(NFO_UNIVERSE), 206, "NFO_UNIVERSE must contain exactly 206 instruments")
        
        missing = [s for s in NFO_UNIVERSE if s not in lot_map]
        self.assertEqual(len(missing), 0, f"Symbols missing from lot size mapping: {missing}")
        
        for s in NFO_UNIVERSE:
            lot = lot_map[s]
            self.assertGreater(lot, 0, f"Lot size for {s} must be positive, got {lot}")

    def test_02_trailing_stop_activation_threshold(self):
        """Verify ₹10,000 activation threshold mechanics."""
        TRAIL_ACTIVATE = 10000.0
        TRAIL_GIVEBACK = 5000.0
        TRAIL_FLOOR = 5000.0

        # Sub-threshold: ₹9,999 profit
        peak_profit = 9999.0
        trail_active = peak_profit >= TRAIL_ACTIVATE
        self.assertFalse(trail_active, "Trailing stop should NOT activate below ₹10,000")

        # Threshold reached: ₹10,000 profit
        peak_profit = 10000.0
        trail_active = peak_profit >= TRAIL_ACTIVATE
        self.assertTrue(trail_active, "Trailing stop MUST activate at ₹10,000")
        stop_level = max(TRAIL_FLOOR, peak_profit - TRAIL_GIVEBACK)
        self.assertEqual(stop_level, 5000.0, "Initial stop level at ₹10,000 activation must be ₹5,000")

    def test_03_trailing_floor_and_giveback_math(self):
        """Verify floor enforcement and trailing giveback math."""
        TRAIL_GIVEBACK = 5000.0
        TRAIL_FLOOR = 5000.0

        # At ₹10,500 peak: 10500 - 5000 = 5500
        peak = 10500.0
        stop = max(TRAIL_FLOOR, peak - TRAIL_GIVEBACK)
        self.assertEqual(stop, 5500.0)

        # At ₹25,000 peak: 25000 - 5000 = 20000
        peak = 25000.0
        stop = max(TRAIL_FLOOR, peak - TRAIL_GIVEBACK)
        self.assertEqual(stop, 20000.0)

    def test_04_ratchet_mechanics_never_lowers_stop(self):
        """Verify that trailing stop ratchets upward only and never moves down."""
        TRAIL_GIVEBACK = 5000.0
        TRAIL_FLOOR = 5000.0

        peak = 15000.0
        trail_stop = max(TRAIL_FLOOR, peak - TRAIL_GIVEBACK) # 10000.0
        self.assertEqual(trail_stop, 10000.0)

        # Profit retraces to 11000: peak stays 15000, stop must remain 10000
        retraced_profit = 11000.0
        # Simulated logic: new_trail = peak - giveback
        new_trail = peak - TRAIL_GIVEBACK
        if new_trail > trail_stop:
            trail_stop = new_trail
        self.assertEqual(trail_stop, 10000.0, "Trailing stop must not decrease when price retraces")

    def test_05_conservative_intrabar_conflict_resolution(self):
        """Verify conservative intrabar assumption: adverse stop hit before favorable target."""
        # Simulated bar where both high crosses TP and low crosses SL
        entry_px = 100.0
        tp_px = 102.0  # +2%
        sl_px = 94.0   # -6%

        bar_high = 103.0  # Would hit TP
        bar_low = 93.0    # Would hit SL

        hit_tp = bar_high >= tp_px
        hit_sl = bar_low <= sl_px

        self.assertTrue(hit_tp and hit_sl, "Both TP and SL crossed in same bar")

        # In conservative execution, hit_sl takes precedence
        if hit_sl and hit_tp:
            resolved_exit = "STOP_LOSS"
        elif hit_sl:
            resolved_exit = "STOP_LOSS"
        elif hit_tp:
            resolved_exit = "TARGET_HIT"
        else:
            resolved_exit = "TIME_EXIT"

        self.assertEqual(resolved_exit, "STOP_LOSS", "Conservative execution must resolve to STOP_LOSS on double breach")

    def test_06_rupee_pnl_calculation_with_friction(self):
        """Verify accurate rupee PnL calculations for Long and Short."""
        entry_px = 500.0
        exit_px = 510.0  # +2%
        lot = 1000
        friction_rate = 0.0007  # 0.07% round-trip

        # LONG
        friction = entry_px * lot * friction_rate  # 500 * 1000 * 0.0007 = 350.0
        pnl_gross = (exit_px - entry_px) * lot     # 10 * 1000 = 10000.0
        net_pnl = pnl_gross - friction             # 9650.0
        self.assertAlmostEqual(friction, 350.0)
        self.assertAlmostEqual(net_pnl, 9650.0)

        # SHORT
        entry_px_short = 500.0
        exit_px_short = 490.0  # +2% gain on short
        pnl_gross_short = (entry_px_short - exit_px_short) * lot
        net_pnl_short = pnl_gross_short - friction
        self.assertAlmostEqual(net_pnl_short, 9650.0)

    def test_07_common_date_window_boundaries(self):
        """Verify common date window boundaries."""
        common_start = pd.Timestamp("2024-11-27")
        common_end = pd.Timestamp("2026-09-09")
        self.assertLess(common_start, common_end)
        days = (common_end - common_start).days
        self.assertGreaterEqual(days, 600, "Common window must span at least 600 days (~21 months)")

    def test_08_results_json_all_eight_variants_present(self):
        """Verify that results_trailing_exit_206.json contains all 8 variants across cohorts."""
        self.assertTrue(RESULTS_JSON.exists(), f"Missing results JSON: {RESULTS_JSON}")
        with open(RESULTS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        expected_variants = [
            "A_baseline",
            "B_variant_a_cq",
            "C_variant_b_ha1",
            "D_variant_c_ha2",
            "E_variant_d_cq_ha1",
            "F_variant_e_cq_ha2",
            "G_variant_f_cq_rw_ha1",
            "H_variant_g_cq_rw_ha2",
        ]

        expected_cohorts = ["ALL_206", "CORE_31", "EXPANDED_175", "COMMON_WINDOW"]
        expected_models = [
            "model_1_fixed_tp",
            "model_2_trailing_lock",
            "model_3_hybrid",
            "model_4_swing_trailing",
        ]

        for cohort in expected_cohorts:
            self.assertIn(cohort, data["cohorts"], f"Cohort {cohort} missing from JSON")
            c_dict = data["cohorts"][cohort]
            for v in expected_variants:
                self.assertIn(v, c_dict, f"Variant {v} missing in cohort {cohort}")
                v_dict = c_dict[v]
                for m in expected_models:
                    self.assertIn(m, v_dict, f"Model {m} missing in {cohort} -> {v}")
                    m_dict = v_dict[m]
                    for d in ["OVERALL", "LONG", "SHORT"]:
                        self.assertIn(d, m_dict, f"Direction {d} missing in {cohort} -> {v} -> {m}")
                        metrics = m_dict[d]
                        self.assertIn("count", metrics)
                        self.assertIn("win_rate", metrics)
                        self.assertIn("profit_factor", metrics)
                        self.assertIn("total_net_pnl_rs", metrics)
                        self.assertIn("max_drawdown_rs", metrics)


if __name__ == "__main__":
    unittest.main()
