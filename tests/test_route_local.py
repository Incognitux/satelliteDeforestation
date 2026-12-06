"""Unit tests for scripts/route_local.py (offline A*/Dijkstra routing)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import route_local  # noqa: E402
from tests.ee_mock import MockEEModule  # noqa: E402


class TestRouteLocal(unittest.TestCase):
    """Tests for CostGrid, A*, gradient constraints, smoothing, alternatives, and fallback."""

    def _make_transform(self, x_min: float = 77.0, y_max: float = 28.0, res: float = 0.001):
        return [res, 0.0, x_min, 0.0, -res, y_max]

    def test_uniform_grid_astar(self) -> None:
        grid = route_local.CostGrid(
            data=np.ones((100, 100), dtype=np.float32),
            transform=self._make_transform(),
        )
        cfg = route_local.RoutingConfig(resolution_m=100, corridor_width_m=100.0, use_astar=True)
        path, cost = route_local.dijkstra_shortest_path(grid, (50, 10), (50, 90), cfg)
        self.assertEqual(len(path), 81)
        self.assertAlmostEqual(cost, 80.0, places=3)

    def test_forest_and_slope_avoidance_and_gradient_enforcement(self) -> None:
        data = np.ones((40, 40), dtype=np.float32)
        # Put a forest block across rows 15..25, cols 15..25
        data[15:25, 15:25] = 100.0

        # Put a 15-degree ridge across rows 0..15, cols 18..22 (north of forest)
        # Road (max_gradient_deg=30) can cross north ridge; Rail (max_gradient_deg=2) must go south
        slope = np.zeros((40, 40), dtype=np.float32)
        slope[0:15, 18:22] = 15.0

        grid = route_local.CostGrid(
            data=data,
            transform=self._make_transform(),
            slope_data=slope,
        )

        rail_cfg = route_local.RoutingConfig(
            resolution_m=100,
            max_gradient_deg=2.0,
            enforce_max_gradient=True,
            corridor_width_m=100.0,
        )
        rail_path, _ = route_local.dijkstra_shortest_path(grid, (12, 5), (12, 35), rail_cfg)
        self.assertTrue(len(rail_path) > 0)
        for r, c in rail_path:
            self.assertLessEqual(grid.get_slope(r, c), 2.0)
            self.assertLess(grid.get_cost(r, c), 100.0)

        # If slope barrier spans entire height, rail (2 deg) fails while road (30 deg) succeeds
        wall_slope = np.zeros((30, 30), dtype=np.float32)
        wall_slope[:, 15] = 15.0
        wall_grid = route_local.CostGrid(
            data=np.ones((30, 30), dtype=np.float32),
            transform=self._make_transform(),
            slope_data=wall_slope,
        )
        road_cfg = route_local.RoutingConfig(
            resolution_m=100, max_gradient_deg=30.0, enforce_max_gradient=True, corridor_width_m=100.0
        )
        road_path, _ = route_local.dijkstra_shortest_path(wall_grid, (15, 2), (15, 28), road_cfg)
        self.assertTrue(len(road_path) > 0)

        rail_blocked_path, rail_blocked_cost = route_local.dijkstra_shortest_path(
            wall_grid, (15, 2), (15, 28), rail_cfg
        )
        self.assertEqual(rail_blocked_path, [])
        self.assertEqual(rail_blocked_cost, float("inf"))

    def test_smooth_path_preserves_90_deg_turn_and_never_cuts_obstacles(self) -> None:
        # Geometric mode (grid=None): keep 90-degree turn, prune collinear intermediate points
        coords_90 = [
            [77.0, 28.0],
            [77.1, 28.0],
            [77.2, 28.0],  # 90-deg turn here
            [77.2, 28.1],
            [77.2, 28.2],
        ]
        smoothed_geom = route_local.smooth_path(coords_90, grid=None, max_angle_deg=45.0)
        self.assertEqual(smoothed_geom, [[77.0, 28.0], [77.2, 28.0], [77.2, 28.2]])

        # Cost-aware mode (grid provided): never cut across forest block or steep slope
        data = np.ones((50, 50), dtype=np.float32)
        data[15:35, 20:30] = 200.0
        slope = np.zeros((50, 50), dtype=np.float32)
        slope[0:15, 20:30] = 20.0
        grid = route_local.CostGrid(data=data, transform=self._make_transform(), slope_data=slope)
        rail_cfg = route_local.RoutingConfig(
            resolution_m=100, max_gradient_deg=2.0, enforce_max_gradient=True, corridor_width_m=100.0
        )
        pixels, _ = route_local.dijkstra_shortest_path(grid, (25, 5), (25, 45), rail_cfg)
        smoothed = route_local.smooth_path(
            route_local.path_to_coordinates(pixels, grid), grid=grid, config=rail_cfg
        )
        self.assertGreaterEqual(len(smoothed), 3)
        for i in range(len(smoothed) - 1):
            self.assertTrue(
                route_local._line_of_sight_safe(smoothed[i], smoothed[i + 1], grid, 5.0, rail_cfg)
            )

    def test_edge_pixel_clamping(self) -> None:
        grid = route_local.CostGrid(
            data=np.ones((20, 25), dtype=np.float32),
            transform=self._make_transform(),
        )
        r_edge, c_edge = grid.world_to_pixel(grid.x_max, grid.y_min, clamp=True)
        self.assertEqual((r_edge, c_edge), (19, 24))
        self.assertTrue(grid.is_valid(r_edge, c_edge))

        self.assertEqual(route_local._clamp_edge_pixel(-1, -1, grid), (0, 0))
        self.assertEqual(route_local._clamp_edge_pixel(20, 25, grid), (19, 24))
        path, _ = route_local.dijkstra_shortest_path(
            grid, (-1, -1), (grid.height, grid.width), route_local.RoutingConfig()
        )
        self.assertTrue(len(path) > 0)

    def test_generate_alternative_routes_distinctness(self) -> None:
        data = np.ones((60, 60), dtype=np.float32)
        data[20:40, 25:35] = 100.0
        grid = route_local.CostGrid(data=data, transform=self._make_transform())
        cfg = route_local.RoutingConfig(resolution_m=100, corridor_width_m=100.0)

        res = route_local.generate_alternative_routes(grid, (30, 5), (30, 55), config=cfg, num_alternatives=1)
        primary = res["primaryRoute"]
        alts = res["alternativeRoutes"]
        self.assertEqual(len(alts), 1)
        alt = alts[0]
        self.assertLess(alt["corridorOverlapPct"], 60.0)
        self.assertNotEqual(primary["pixels"], alt["pixels"])

    def test_compute_route_local_success_and_fallback_preservation(self) -> None:
        h, w = 20, 20
        cost_arr = np.ones((h, w), dtype=np.float32).tolist()
        slope_arr = np.zeros((h, w), dtype=np.float32).tolist()
        mock_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {
                "properties": {"cost": cost_arr, "slope": slope_arr}
            }
        )
        bounds = [77.0, 20.0, 77.02, 20.02]
        corridor_geom = mock_ee.Geometry.Rectangle(bounds)
        cost_img = mock_ee.Image("cost")

        cost_grid_data = {
            "start": [77.002, 20.01],
            "end": [77.018, 20.01],
            "cost_image": cost_img,
            "corridor_geometry": corridor_geom,
            "bounds": bounds,
            "crs": "EPSG:4326",
            "scale": 100,
        }
        ok = route_local.compute_route_local(cost_grid_data, include_alternatives=True)
        self.assertEqual(ok["method"], "local_dijkstra")
        self.assertIn("alternativeRoutes", ok)
        self.assertGreater(len(ok["geometry"]["coordinates"]), 1)

        # Now force an error in sampleRectangle -> must preserve local_dijkstra_fallback
        bad_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {"properties": {}}
        )
        bad_data = {
            **cost_grid_data,
            "cost_image": bad_ee.Image("empty"),
        }
        fb = route_local.compute_route_local(bad_data, include_alternatives=True)
        self.assertEqual(fb["method"], "local_dijkstra_fallback")
        self.assertEqual(fb["geometry"]["coordinates"], [cost_grid_data["start"], cost_grid_data["end"]])
        self.assertIn("fallback_reason", fb)


if __name__ == "__main__":
    unittest.main()
