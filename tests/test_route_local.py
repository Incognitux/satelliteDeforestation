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

    def test_b1_fastest_ignores_forest_and_wdpa_but_respects_slope(self) -> None:
        h, w = 40, 40
        data = np.ones((h, w), dtype=np.float32)
        forest = np.zeros((h, w), dtype=np.float32)
        protected = np.zeros((h, w), dtype=np.float32)
        slope = np.zeros((h, w), dtype=np.float32)

        # Forest + WDPA across middle columns (rows 10..30, cols 18..26)
        forest[10:30, 18:26] = 80.0
        protected[12:28, 20:24] = 200.0
        data[10:30, 18:26] = 81.0
        data[12:28, 20:24] = 281.0

        # Steep ridge (> 30 deg) blocking row 20 at cols 10..13 (must detour around slope!)
        slope[17:24, 10:13] = 35.0

        grid = route_local.CostGrid(
            data=data,
            transform=self._make_transform(),
            slope_data=slope,
            forest_data=forest,
            protected_data=protected,
        )

        fastest_cfg = route_local.get_routing_config(
            infrastructure_type="road", preset="fastest", resolution_m=100
        )
        self.assertTrue(fastest_cfg.ignore_ecology)
        self.assertEqual(fastest_cfg.forest_weight, 0.0)

        fast_path, _ = route_local.dijkstra_shortest_path(grid, (20, 5), (20, 35), fastest_cfg)
        self.assertTrue(len(fast_path) > 0)
        # Must respect steep terrain gradient cap
        for r, c in fast_path:
            self.assertLessEqual(grid.get_slope(r, c), fastest_cfg.max_gradient_deg)
        # Must ignore forest & WDPA barriers (cuts right through them)
        self.assertTrue(any(grid.get_forest(r, c) > 0 for r, c in fast_path))
        self.assertTrue(any(grid.get_protected(r, c) > 0 for r, c in fast_path))

        # Smoothing with ignore_ecology=True must allow shortcuts through ignored forest
        fast_coords = route_local.smooth_path(
            route_local.path_to_coordinates(fast_path, grid), grid=grid, config=fastest_cfg
        )
        self.assertGreaterEqual(len(fast_coords), 2)

        # Greenest avoids both steep ridge and forest/WDPA
        green_cfg = route_local.get_routing_config(
            infrastructure_type="road", preset="greenest", resolution_m=100
        )
        green_path, _ = route_local.dijkstra_shortest_path(grid, (20, 5), (20, 35), green_cfg)
        self.assertTrue(len(green_path) > 0)
        self.assertTrue(all(grid.get_forest(r, c) == 0.0 for r, c in green_path))
        self.assertTrue(all(grid.get_protected(r, c) == 0.0 for r, c in green_path))

    def test_w1_forest_weight_monotonicity_and_infrastructure_configs(self) -> None:
        required_keys = {
            "max_gradient_deg",
            "corridor_width_m",
            "slope_weight",
            "protected_weight",
            "river_weight",
            "default_forest_weight",
        }
        for infra in ("road", "rail", "railway", "pipeline", "transmission"):
            self.assertIn(infra, route_local.INFRASTRUCTURE_CONFIGS)
            self.assertTrue(required_keys.issubset(route_local.INFRASTRUCTURE_CONFIGS[infra].keys()))
            cfg = route_local.get_routing_config(infrastructure_type=infra, resolution_m=100)
            self.assertEqual(cfg.max_gradient_deg, route_local.INFRASTRUCTURE_CONFIGS[infra]["max_gradient_deg"])

        # Synthetic grid with a narrow forest patch (short straight path crosses 10 forest cells;
        # detour around north/south is longer but crosses fewer/zero forest cells)
        h, w = 40, 40
        forest = np.zeros((h, w), dtype=np.float32)
        forest[16:24, 15:25] = 35.0
        # Moderate buffer ring so intermediate weights transition gradually
        forest[13:27, 13:27] = np.maximum(forest[13:27, 13:27], 1.5)
        data = 1.0 + forest
        grid = route_local.CostGrid(
            data=data,
            transform=self._make_transform(),
            forest_data=forest,
        )

        start_pt = list(grid.pixel_to_world(20, 5))
        end_pt = list(grid.pixel_to_world(20, 35))
        base_cfg = route_local.get_routing_config("road", resolution_m=100)
        sweep = route_local.compute_tradeoff_sweep(
            grid, start_pt, end_pt, base_cfg, weights=[0.0, 1.0, 5.0, 10.0, 100.0]
        )
        self.assertEqual(len(sweep), 5)

        forests = [pt["forest_ha"] for pt in sweep]
        dists = [pt["distance_km"] for pt in sweep]
        for i in range(len(sweep) - 1):
            self.assertGreaterEqual(forests[i], forests[i + 1])
            self.assertLessEqual(dists[i], dists[i + 1] + 0.05)
        self.assertGreater(forests[0], forests[-1])
        self.assertLess(dists[0], dists[-1])

    def test_t1_t3_tradeoff_sweep_and_knee_finder(self) -> None:
        # 1. Analytic Pareto front: interior knee at weight=2.0
        pareto = [
            {"weight": 0.0, "distance_km": 10.0, "forest_ha": 100.0},
            {"weight": 0.5, "distance_km": 10.3, "forest_ha": 60.0},
            {"weight": 1.0, "distance_km": 10.6, "forest_ha": 25.0},
            {"weight": 2.0, "distance_km": 11.0, "forest_ha": 8.0},
            {"weight": 5.0, "distance_km": 13.5, "forest_ha": 4.0},
            {"weight": 10.0, "distance_km": 17.0, "forest_ha": 1.0},
            {"weight": 20.0, "distance_km": 20.0, "forest_ha": 0.0},
        ]
        knee = route_local.find_knee_weight(pareto)
        self.assertEqual(knee, 2.0)

        # 2. Identical routes fallback
        identical = [
            {"weight": 0.0, "distance_km": 12.0, "forest_ha": 0.0},
            {"weight": 5.0, "distance_km": 12.0, "forest_ha": 0.0},
            {"weight": 20.0, "distance_km": 12.0, "forest_ha": 0.0},
        ]
        self.assertEqual(route_local.find_knee_weight(identical), 2.5)

        # 3. End-to-end sweep + knee on synthetic grid
        h, w = 50, 50
        forest = np.zeros((h, w), dtype=np.float32)
        forest[18:32, 18:32] = 40.0
        grid = route_local.CostGrid(
            data=1.0 + forest,
            transform=self._make_transform(),
            forest_data=forest,
        )
        start_pt = list(grid.pixel_to_world(25, 5))
        end_pt = list(grid.pixel_to_world(25, 45))
        base_cfg = route_local.get_routing_config("road", resolution_m=100)
        sweep = route_local.compute_tradeoff_sweep(grid, start_pt, end_pt, base_cfg)
        self.assertEqual(len(sweep), 10)
        self.assertIn("path_coords", sweep[0])
        chosen = route_local.find_knee_weight(sweep)
        self.assertIn(chosen, [pt["weight"] for pt in sweep])
        self.assertGreater(chosen, 0.0)
        self.assertLess(chosen, 20.0)

    def test_u7_p3_forest_segments_and_grid_breakdown(self) -> None:
        h, w = 30, 30
        forest = np.zeros((h, w), dtype=np.float32)
        protected = np.zeros((h, w), dtype=np.float32)
        water = np.zeros((h, w), dtype=np.float32)
        slope = np.zeros((h, w), dtype=np.float32)

        slope[:, 5:8] = 10.0
        forest[:, 10:15] = 50.0
        protected[:, 18:20] = 200.0
        water[:, 22:24] = 80.0

        grid = route_local.CostGrid(
            data=1.0 + forest + protected + water,
            transform=self._make_transform(),
            slope_data=slope,
            forest_data=forest,
            protected_data=protected,
            water_data=water,
        )
        start_pt = list(grid.pixel_to_world(15, 2))
        end_pt = list(grid.pixel_to_world(15, 28))
        coords = [start_pt, end_pt]

        seg_fc = route_local.extract_forest_segments(coords, grid, corridor_width_m=60.0)
        self.assertEqual(seg_fc["type"], "FeatureCollection")
        self.assertEqual(len(seg_fc["features"]), 1)
        seg_coords = seg_fc["features"][0]["geometry"]["coordinates"]
        self.assertGreaterEqual(len(seg_coords), 2)
        # Forest segment endpoints must lie inside forest columns [10, 15)
        f_lon_min, _ = grid.pixel_to_world(15, 10)
        f_lon_max, _ = grid.pixel_to_world(15, 14)
        self.assertGreaterEqual(seg_coords[0][0], f_lon_min - grid.x_res)
        self.assertLessEqual(seg_coords[-1][0], f_lon_max + grid.x_res)

        cfg = route_local.get_routing_config("road", resolution_m=100)
        breakdown = route_local.compute_route_grid_breakdown(coords, grid, cfg)
        self.assertGreater(breakdown["forestCrossedHa"], 0.0)
        self.assertGreater(breakdown["protectedCrossedHa"], 0.0)
        self.assertEqual(breakdown["waterCrossings"], 1)
        self.assertGreater(breakdown["meanSlopeDeg"], 0.0)
        self.assertGreater(breakdown["slopePenalty"], 0.0)
        self.assertGreater(breakdown["impactScore"], 0.0)
        self.assertIn("formula", breakdown["impactComponents"])

    def test_create_cost_grid_from_gee_five_bands_and_preset_routes(self) -> None:
        h, w = 30, 30
        forest_arr = np.zeros((h, w), dtype=np.float32)
        forest_arr[10:20, 12:18] = 60.0
        prot_arr = np.zeros((h, w), dtype=np.float32)
        water_arr = np.zeros((h, w), dtype=np.float32)
        slope_arr = np.zeros((h, w), dtype=np.float32)
        cost_arr = 1.0 + forest_arr

        mock_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {
                "properties": {
                    "cost": cost_arr.tolist(),
                    "slope": slope_arr.tolist(),
                    "forest_cost": forest_arr.tolist(),
                    "protected_cost": prot_arr.tolist(),
                    "water_cost": water_arr.tolist(),
                }
            }
        )
        bounds = [77.0, 20.0, 77.03, 20.03]
        grid = route_local.create_cost_grid_from_gee(
            mock_ee.Image("multi"),
            mock_ee.Geometry.Rectangle(bounds),
            scale=100,
            bounds=bounds,
        )
        self.assertEqual(mock_ee.tracker.sample_rectangle_calls, 1)
        self.assertIsNotNone(grid.forest_data)
        self.assertIsNotNone(grid.protected_data)
        self.assertIsNotNone(grid.water_data)

        start_pt = list(grid.pixel_to_world(15, 3))
        end_pt = list(grid.pixel_to_world(15, 26))
        presets = route_local.compute_preset_routes(
            grid, start_pt, end_pt, infrastructure_type="road", auto_knee=True
        )
        for key in ("fastest", "balanced", "greenest"):
            self.assertIn(key, presets)
            self.assertIn("forestSegments", presets[key])
            self.assertIn("impactComponents", presets[key])
        self.assertLessEqual(presets["fastest"]["distanceKm"], presets["greenest"]["distanceKm"])
        self.assertGreaterEqual(presets["fastest"]["forestCrossedHa"], presets["greenest"]["forestCrossedHa"])
        self.assertGreater(presets["fastest"]["forestCrossedHa"], 0.0)
        self.assertEqual(presets["greenest"]["forestCrossedHa"], 0.0)
        self.assertEqual(presets["fastest"]["extraKmVsFastest"], 0.0)
        self.assertGreater(presets["greenest"]["forestReductionPctVsFastest"], 0.0)


if __name__ == "__main__":
    unittest.main()

