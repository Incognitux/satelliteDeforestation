"""Unit tests for scripts/cost_surface.py and EE_PROJECT env requirements."""

from __future__ import annotations

import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cost_surface  # noqa: E402
import init as repo_init  # noqa: E402
import metrics  # noqa: E402
import metrics_hansen  # noqa: E402
from tests.ee_mock import MockEEModule  # noqa: E402


class TestCostSurface(unittest.TestCase):
    """Tests for cost surface builders with mocked ee and EE_PROJECT validation."""

    def test_water_and_protected_areas_cost_surfaces(self) -> None:
        mock_ee = MockEEModule()
        region = mock_ee.Geometry.Rectangle([77.0, 20.0, 77.5, 20.5])

        with patch.object(cost_surface, "ee", mock_ee):
            water_img = cost_surface.create_water_cost_surface(region=region, water_cost=80.0)
            pa_img = cost_surface.create_protected_areas_cost_surface(region=region, protected_cost=100.0)

        self.assertEqual(water_img.bands, ["water_cost"])
        self.assertEqual(pa_img.bands, ["protected_cost"])

    def test_terrain_baseline_cost_surface(self) -> None:
        mock_ee = MockEEModule()
        region = mock_ee.Geometry.Rectangle([77.0, 20.0, 77.5, 20.5])

        with patch.object(cost_surface, "ee", mock_ee):
            baseline = cost_surface.create_terrain_baseline_cost_surface(
                region=region, slope_weight=0.5, max_slope_cost=10.0
            )

        self.assertEqual(baseline.bands, ["cost"])
        self.assertEqual(mock_ee.tracker.get_info_calls, 0)

    def test_composite_cost_surface_and_tile_url(self) -> None:
        mock_ee = MockEEModule()
        region = mock_ee.Geometry.Rectangle([77.0, 20.0, 77.5, 20.5])

        with (
            patch.object(cost_surface, "ee", mock_ee),
            patch.object(metrics_hansen, "ee", mock_ee),
            patch.object(metrics, "ee", mock_ee),
        ):
            comp = cost_surface.create_composite_cost_surface(year=2024, region=region, use_hansen=True)
            url = cost_surface.get_cost_surface_tile_url(comp)

        self.assertEqual(comp.bands, ["composite_cost"])
        self.assertEqual(mock_ee.tracker.get_map_id_calls, 1)
        self.assertIn("{z}/{x}/{y}", url)
        self.assertIn("mock_token_xyz", url)

    def test_ee_project_env_requirement(self) -> None:
        # 1) init.py requires EE_PROJECT
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EE_PROJECT", None)
            with self.assertRaises(RuntimeError) as ctx:
                repo_init.init_earth_engine()
            self.assertIn("EE_PROJECT", str(ctx.exception))

        # 2) scripts/cost_surface.py __main__ requires EE_PROJECT
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EE_PROJECT", None)
            with self.assertRaises(ValueError) as ctx2:
                runpy.run_path(str(SCRIPTS_DIR / "cost_surface.py"), run_name="__main__")
            self.assertIn("EE_PROJECT", str(ctx2.exception))

        # 3) webmap.backend.main.init_ee(raise_on_error=True) requires EE_PROJECT
        import webmap.backend.main as backend_main

        orig_init = backend_main._ee_initialized
        try:
            backend_main._ee_initialized = False
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("EE_PROJECT", None)
                with self.assertRaises(RuntimeError) as ctx3:
                    backend_main.init_ee(raise_on_error=True)
                self.assertIn("EE_PROJECT", str(ctx3.exception))
        finally:
            backend_main._ee_initialized = orig_init


if __name__ == "__main__":
    unittest.main()
