"""Unit tests for scripts/metrics_hansen.py (mocked ee, offline)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import metrics_hansen  # noqa: E402
from tests.ee_mock import MockEEModule  # noqa: E402


class TestMetricsHansen(unittest.TestCase):
    """Tests for Hansen GFC thresholds, MMU filtering, adaptive corridor, and batched getInfo."""

    def test_defaults_and_mmu_min_pixels(self) -> None:
        self.assertEqual(metrics_hansen.DEFAULT_TREE_COVER_THRESHOLD, 30)
        self.assertEqual(metrics_hansen.MIN_MAPPING_UNIT_HA, 0.5)
        self.assertEqual(round(metrics_hansen.MIN_MAPPING_UNIT_HA / 0.09), 6)

        mock_ee = MockEEModule()
        with patch.object(metrics_hansen, "ee", mock_ee):
            img = metrics_hansen.get_annual_loss_mask(2022)
        self.assertIsNotNone(img)
        gte_ops = [op for op in mock_ee.tracker.operations if op[0] == "gte"]
        # One gte(30) for treecover2000, one gte(6) for MMU patch_area
        self.assertTrue(any(val == 6 for _, val in gte_ops), f"Expected gte(6) MMU op, got {gte_ops}")

    def test_gain_applied_only_from_2012_onward(self) -> None:
        mock_ee = MockEEModule()
        with patch.object(metrics_hansen, "ee", mock_ee):
            metrics_hansen.get_forest_mask_year(2010)
            ops_2010 = [op[0] for op in mock_ee.tracker.operations]
            self.assertNotIn("Or", ops_2010)

            mock_ee.tracker.reset()
            metrics_hansen.get_forest_mask_year(2015)
            ops_2015 = [op[0] for op in mock_ee.tracker.operations]
            self.assertIn("Or", ops_2015)

    def test_adaptive_corridor_stays_under_220k_pixels(self) -> None:
        small = metrics_hansen._compute_adaptive_corridor(
            start=[77.0, 20.0], end=[77.2, 20.2], buffer_km=2.0, routing_scale=100
        )
        self.assertLessEqual(small["est_pixels"], 220000)

        # Large (<100 km) corridor with fine 30m scale & 25km buffer must auto-scale <= 220,000 px
        large = metrics_hansen._compute_adaptive_corridor(
            start=[77.0, 20.0], end=[77.6, 20.6], buffer_km=25.0, routing_scale=30
        )
        self.assertLessEqual(large["est_pixels"], 220000)
        self.assertGreater(large["effective_scale"], 30)

    def test_compute_metrics_hansen_batched_getinfo_calls(self) -> None:
        def _reduce_region(bands, _geom):
            out = {}
            for b in bands:
                if b.startswith("forest_"):
                    yr = int(b.split("_")[1])
                    out[b] = 5000.0 - (yr - 2015) * 10.0
                elif b.startswith("loss_"):
                    out[b] = 10.0
                else:
                    out[b] = 0.0
            return out

        mock_ee = MockEEModule(reduce_region_fn=_reduce_region)
        geom = {
            "type": "Polygon",
            "coordinates": [[[77.0, 20.0], [77.2, 20.0], [77.2, 20.2], [77.0, 20.2], [77.0, 20.0]]],
        }
        with patch.object(metrics_hansen, "ee", mock_ee):
            res = metrics_hansen.compute_metrics_hansen(geom, year_start=2015, year_end=2024)

        # Regardless of 10-year span, exactly 3 .getInfo() calls:
        # 1) bounds + area, 2) batched forest cover, 3) batched loss area
        self.assertEqual(mock_ee.tracker.get_info_calls, 3)
        self.assertEqual(len(res["trendData"]), 10)
        self.assertAlmostEqual(res["forestAreaHa"], 4910.0)
        self.assertAlmostEqual(res["netChangeHa"], -90.0)
        self.assertAlmostEqual(res["annualLossHa"], 10.0)
        self.assertEqual(res["scaleUsed"], 30)

    def test_compute_metrics_hansen_rejects_outside_india(self) -> None:
        mock_ee = MockEEModule()
        outside_geom = {
            "type": "Polygon",
            "coordinates": [[[10.0, 20.0], [10.2, 20.0], [10.2, 20.2], [10.0, 20.2], [10.0, 20.0]]],
        }
        with patch.object(metrics_hansen, "ee", mock_ee):
            with self.assertRaises(ValueError):
                metrics_hansen.compute_metrics_hansen(outside_geom, year_start=2020, year_end=2024)

    def test_export_cost_grid_for_routing_lazy_zero_getinfo(self) -> None:
        mock_ee = MockEEModule()
        with patch.object(metrics_hansen, "ee", mock_ee):
            res = metrics_hansen.export_cost_grid_for_routing(
                start=[77.0, 20.0],
                end=[77.1, 20.1],
                buffer_km=2.0,
                year=2024,
                infrastructure_type="rail",
                include_slope=True,
            )
        self.assertEqual(mock_ee.tracker.get_info_calls, 0)
        self.assertEqual(res["cost_image"].bands, ["cost", "slope"])
        self.assertTrue(res["includes_slope"])
        self.assertFalse(res["includes_components"])

    def test_export_cost_grid_for_routing_include_components_five_bands_zero_getinfo(self) -> None:
        mock_ee = MockEEModule()
        with patch.object(metrics_hansen, "ee", mock_ee):
            res = metrics_hansen.export_cost_grid_for_routing(
                start=[77.0, 20.0],
                end=[77.1, 20.1],
                buffer_km=2.0,
                year=2024,
                infrastructure_type="road",
                include_slope=True,
                include_components=True,
            )
        self.assertEqual(mock_ee.tracker.get_info_calls, 0)
        self.assertEqual(
            res["cost_image"].bands,
            ["cost", "slope", "forest_cost", "protected_cost", "water_cost"],
        )
        self.assertTrue(res["includes_slope"])
        self.assertTrue(res["includes_components"])


if __name__ == "__main__":
    unittest.main()

