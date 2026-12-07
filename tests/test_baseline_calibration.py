"""Offline B2/W2 baseline & preset calibration tests for 3 representative India corridors.

All test coordinates and synthetic terrain/forest CostGrid fixtures are isolated
to this test file per AGENTS.md. Live GEE checks are guarded by `EE_PROJECT` and
skipped cleanly when Earth Engine is not configured locally.
"""

from __future__ import annotations

import math
import os
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import metrics_hansen  # noqa: E402
import route_local  # noqa: E402


@dataclass(frozen=True)
class CorridorFixtureSpec:
    """Specification for a representative India routing corridor benchmark."""

    name: str
    start: Tuple[float, float]
    end: Tuple[float, float]
    routing_scale_m: int
    buffer_km: float
    expected_road_range_km: Tuple[float, float]
    ridge_specs: Tuple[Tuple[float, float, float, float, float], ...]
    forest_specs: Tuple[Tuple[float, float, float, float, float], ...]
    water_specs: Tuple[Tuple[float, float, float, float, float], ...]


# Demo/test corridor coordinates live strictly inside tests/ per AGENTS.md.
CORRIDOR_SPECS: Tuple[CorridorFixtureSpec, ...] = (
    CorridorFixtureSpec(
        name="Kochi -> Tuticorin (Western Ghats)",
        start=(76.2673, 9.9312),
        end=(78.1348, 8.7642),
        routing_scale_m=1000,
        buffer_km=90.0,
        expected_road_range_km=(195.0, 310.0),
        ridge_specs=(
            # Central Cardamom/Varushanad >30 deg ridge blocking direct chord, forcing pass north
            (0.30, 0.60, -200.0, 36.0, 35.0),
            # Secondary ridge separating intermediate valley from outer rocky foothills
            (0.14, 0.86, 56.0, 62.0, 35.0),
            # Outer rocky foothills (<= 30 deg road cap, high slope engineering cost)
            (0.14, 0.86, 62.0, 200.0, 27.0),
        ),
        forest_specs=(
            # Dense forest covering the shortest mountain pass
            (0.16, 0.84, -200.0, 46.0, 70.0),
            # Narrow moderate forest patch along intermediate valley
            (0.47, 0.50, 46.0, 56.0, 30.0),
        ),
        water_specs=((0.72, 0.74, -200.0, 200.0, 20.0),),
    ),
    CorridorFixtureSpec(
        name="Bengaluru -> Mysuru (Cauvery Basin)",
        start=(77.5946, 12.9716),
        end=(76.6394, 12.2958),
        routing_scale_m=700,
        buffer_km=55.0,
        expected_road_range_km=(130.0, 170.0),
        ridge_specs=(
            (0.30, 0.60, -200.0, 20.0, 35.0),
            (0.14, 0.86, 33.0, 38.0, 35.0),
            (0.14, 0.86, 38.0, 200.0, 27.0),
        ),
        forest_specs=(
            (0.16, 0.84, -200.0, 26.0, 65.0),
            (0.47, 0.50, 26.0, 33.0, 30.0),
        ),
        water_specs=((0.65, 0.67, -200.0, 200.0, 20.0),),
    ),
    CorridorFixtureSpec(
        name="Pune -> Satara (Sahyadri Foothills)",
        start=(73.8567, 18.5204),
        end=(74.0183, 17.6805),
        routing_scale_m=600,
        buffer_km=46.0,
        expected_road_range_km=(98.0, 130.0),
        ridge_specs=(
            (0.32, 0.60, -200.0, 17.0, 35.0),
            (0.14, 0.86, 28.0, 32.0, 35.0),
            (0.14, 0.86, 32.0, 200.0, 27.0),
        ),
        forest_specs=(
            (0.16, 0.84, -200.0, 22.0, 65.0),
            (0.47, 0.50, 22.0, 28.0, 30.0),
        ),
        water_specs=((0.25, 0.27, -200.0, 200.0, 20.0),),
    ),
)


def _corridor_local_axes(
    start: Sequence[float],
    end: Sequence[float],
    lons: np.ndarray,
    lats: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    """Project grid cell centers onto normalized along-chord `u` and perpendicular `v` (km)."""
    mid_lat = (float(start[1]) + float(end[1])) / 2.0
    m_per_deg_lat = 111320.0
    m_per_deg_lon = max(1e-6, 111320.0 * math.cos(math.radians(mid_lat)))

    dx = (float(end[0]) - float(start[0])) * m_per_deg_lon
    dy = (float(end[1]) - float(start[1])) * m_per_deg_lat
    length_m = max(1.0, math.hypot(dx, dy))
    ux, uy = dx / length_m, dy / length_m
    vx, vy = -uy, ux

    px = (lons - float(start[0])) * m_per_deg_lon
    py = (lats - float(start[1])) * m_per_deg_lat
    along = (px * ux + py * uy) / length_m
    perp_km = (px * vx + py * vy) / 1000.0
    return along, perp_km


def build_synthetic_corridor_grid(
    spec: CorridorFixtureSpec,
    include_ridges: bool = True,
) -> Tuple[route_local.CostGrid, Dict[str, Any]]:
    """Build an EPSG:4326 multi-band synthetic CostGrid matching `_compute_adaptive_corridor`."""
    start = [spec.start[0], spec.start[1]]
    end = [spec.end[0], spec.end[1]]
    info = metrics_hansen._compute_adaptive_corridor(
        start, end, buffer_km=spec.buffer_km, routing_scale=spec.routing_scale_m
    )
    min_lon, min_lat, max_lon, max_lat = [float(v) for v in info["bounds"]]
    x_res = float(info["transform"][0])
    y_res = abs(float(info["transform"][4]))

    width = max(20, int(round((max_lon - min_lon) / x_res)))
    height = max(20, int(round((max_lat - min_lat) / y_res)))
    transform = [
        (max_lon - min_lon) / width,
        0.0,
        min_lon,
        0.0,
        -(max_lat - min_lat) / height,
        max_lat,
    ]

    rr, cc = np.mgrid[0:height, 0:width]
    lons = min_lon + (cc + 0.5) * transform[0]
    lats = max_lat - (rr + 0.5) * abs(transform[4])
    along, perp_km = _corridor_local_axes(start, end, lons, lats)

    slope = np.full((height, width), 2.0, dtype=np.float32)
    forest = np.zeros((height, width), dtype=np.float32)
    water = np.zeros((height, width), dtype=np.float32)

    if include_ridges:
        for u0, u1, v0, v1, slope_deg in spec.ridge_specs:
            mask = (along >= u0) & (along <= u1) & (perp_km >= v0) & (perp_km <= v1)
            slope = np.where(mask, np.float32(slope_deg), slope)

    for u0, u1, v0, v1, forest_cost in spec.forest_specs:
        mask = (along >= u0) & (along <= u1) & (perp_km >= v0) & (perp_km <= v1)
        forest = np.where(mask, np.maximum(forest, np.float32(forest_cost)), forest)

    for u0, u1, v0, v1, water_cost in spec.water_specs:
        mask = (along >= u0) & (along <= u1) & (perp_km >= v0) & (perp_km <= v1)
        water = np.where(mask, np.maximum(water, np.float32(water_cost)), water)

    total_cost = (1.0 + forest + water + (slope / 45.0) * 20.0).astype(np.float32)
    grid = route_local.CostGrid(
        data=total_cost,
        transform=transform,
        crs="EPSG:4326",
        slope_data=slope,
        forest_data=forest,
        water_data=water,
    )
    return grid, info


class TestBaselineAndPresetCalibration(unittest.TestCase):
    """Calibration & validation suite for Phase 10 B2 and Phase 11 W2."""

    def test_preset_weights_match_calibrated_defaults(self) -> None:
        self.assertEqual(route_local.ROUTE_PRESETS["fastest"]["forest_weight"], 0.0)
        self.assertTrue(route_local.ROUTE_PRESETS["fastest"]["ignore_ecology"])
        self.assertEqual(route_local.ROUTE_PRESETS["balanced"]["forest_weight"], 2.5)
        self.assertFalse(route_local.ROUTE_PRESETS["balanced"]["ignore_ecology"])
        self.assertEqual(route_local.ROUTE_PRESETS["greenest"]["forest_weight"], 10.0)
        self.assertFalse(route_local.ROUTE_PRESETS["greenest"]["ignore_ecology"])

    def test_b2_normal_terrain_baseline_matches_physical_bounds(self) -> None:
        """On normal low-slope terrain (no steep >30 deg ridge), fastest stays near straight-line."""
        for spec in CORRIDOR_SPECS:
            with self.subTest(corridor=spec.name):
                grid, info = build_synthetic_corridor_grid(spec, include_ridges=False)
                self.assertGreaterEqual(info["effective_scale"], 500)
                self.assertLessEqual(info["effective_scale"], 1000)

                haversine_km = route_local.haversine_distance(
                    spec.start[1], spec.start[0], spec.end[1], spec.end[0]
                )
                res = route_local.compute_preset_routes(
                    grid,
                    list(spec.start),
                    list(spec.end),
                    infrastructure_type="road",
                    auto_knee=False,
                )
                fastest = res["fastest"]
                detour_factor = float(fastest["distanceKm"]) / haversine_km
                self.assertGreaterEqual(detour_factor, 0.80)
                self.assertLessEqual(detour_factor, 1.15)
                self.assertLessEqual(detour_factor, 2.00)

    def test_b2_ridge_terrain_detour_and_gradient_bounds(self) -> None:
        """B2: fastest detours around >30 deg ridges within realistic 1.05x-1.35x road factor."""
        for spec in CORRIDOR_SPECS:
            with self.subTest(corridor=spec.name):
                grid, info = build_synthetic_corridor_grid(spec, include_ridges=True)
                self.assertEqual(grid.crs, "EPSG:4326")
                self.assertGreaterEqual(info["effective_scale"], 500)
                self.assertLessEqual(info["effective_scale"], 1000)

                haversine_km = route_local.haversine_distance(
                    spec.start[1], spec.start[0], spec.end[1], spec.end[0]
                )
                res = route_local.compute_preset_routes(
                    grid,
                    list(spec.start),
                    list(spec.end),
                    infrastructure_type="road",
                    auto_knee=True,
                )
                fastest = res["fastest"]
                dist_km = float(fastest["distanceKm"])
                detour_factor = dist_km / haversine_km

                # Never >20% shorter than straight line, never >2x inflated, within 1.05-1.35x road detour
                self.assertGreaterEqual(dist_km, 0.80 * haversine_km)
                self.assertLessEqual(dist_km, 2.00 * haversine_km)
                self.assertGreaterEqual(detour_factor, 1.05)
                self.assertLessEqual(detour_factor, 1.35)
                self.assertGreaterEqual(dist_km, spec.expected_road_range_km[0])
                self.assertLessEqual(dist_km, spec.expected_road_range_km[1])

                # Fastest respects road max_gradient_deg (30.0 deg) on every route vertex
                coords = fastest["geometry"]["coordinates"]
                for lon, lat in coords:
                    row, col = grid.world_to_pixel(lon, lat, clamp=True)
                    self.assertLessEqual(grid.get_slope(row, col), 30.0)

    def test_w2_presets_distinct_and_ordered_across_corridors(self) -> None:
        """W2: fastest, balanced (auto-knee & default 2.5), and greenest produce distinct trade-offs."""
        for spec in CORRIDOR_SPECS:
            for auto_knee in (True, False):
                with self.subTest(corridor=spec.name, auto_knee=auto_knee):
                    grid, _ = build_synthetic_corridor_grid(spec, include_ridges=True)
                    res = route_local.compute_preset_routes(
                        grid,
                        list(spec.start),
                        list(spec.end),
                        infrastructure_type="road",
                        auto_knee=auto_knee,
                    )
                    fastest = res["fastest"]
                    balanced = res["balanced"]
                    greenest = res["greenest"]

                    self.assertEqual(fastest["forestWeight"], 0.0)
                    self.assertEqual(greenest["forestWeight"], 10.0)
                    if not auto_knee:
                        self.assertEqual(balanced["forestWeight"], 2.5)
                    else:
                        self.assertGreater(balanced["forestWeight"], 0.0)
                        self.assertLess(balanced["forestWeight"], 10.0)

                    # Distinct distances: fastest < balanced < greenest
                    self.assertLess(fastest["distanceKm"], balanced["distanceKm"])
                    self.assertLess(balanced["distanceKm"], greenest["distanceKm"])

                    # Distinct forest impacts (ha): fastest > balanced > greenest
                    self.assertGreater(fastest["forestCrossedHa"], balanced["forestCrossedHa"])
                    self.assertGreater(balanced["forestCrossedHa"], greenest["forestCrossedHa"])
                    self.assertGreater(balanced["forestReductionPctVsFastest"], 0.0)
                    self.assertGreater(
                        greenest["forestReductionPctVsFastest"],
                        balanced["forestReductionPctVsFastest"],
                    )

                    # Distinct geometries
                    c_fast = fastest["geometry"]["coordinates"]
                    c_bal = balanced["geometry"]["coordinates"]
                    c_grn = greenest["geometry"]["coordinates"]
                    self.assertNotEqual(c_fast, c_bal)
                    self.assertNotEqual(c_bal, c_grn)
                    self.assertNotEqual(c_fast, c_grn)

    def test_tradeoff_sweep_and_knee_weight_on_three_corridors(self) -> None:
        """Verify compute_tradeoff_sweep monotonicity and interior find_knee_weight selection."""
        for spec in CORRIDOR_SPECS:
            with self.subTest(corridor=spec.name):
                grid, info = build_synthetic_corridor_grid(spec, include_ridges=True)
                cfg = route_local.get_routing_config(
                    infrastructure_type="road",
                    resolution_m=int(info["effective_scale"]),
                )
                sweep = route_local.compute_tradeoff_sweep(
                    grid, list(spec.start), list(spec.end), cfg
                )
                self.assertEqual(len(sweep), len(route_local.DEFAULT_TRADEOFF_WEIGHTS))

                forests = [float(pt["forest_ha"]) for pt in sweep]
                dists = [float(pt["distance_km"]) for pt in sweep]

                for idx in range(len(sweep) - 1):
                    self.assertGreaterEqual(forests[idx], forests[idx + 1])

                self.assertGreater(forests[0], forests[-1])
                self.assertLess(dists[0], dists[-1])

                knee = route_local.find_knee_weight(sweep)
                self.assertIn(knee, [float(pt["weight"]) for pt in sweep])
                self.assertGreater(knee, 0.0)
                self.assertLess(knee, 20.0)

    @unittest.skipUnless(
        bool(os.environ.get("EE_PROJECT")),
        "EE_PROJECT not set; skipping live GEE calibration check (offline models verified above)",
    )
    def test_live_gee_kochi_tuticorin_calibration_smoke(self) -> None:
        """Optional live GEE check across all 3 India corridors when EE_PROJECT is set."""
        import ee

        ee.Initialize(project=os.environ["EE_PROJECT"])
        for spec in CORRIDOR_SPECS:
            with self.subTest(corridor=spec.name):
                haversine_km = route_local.haversine_distance(
                    spec.start[1], spec.start[0], spec.end[1], spec.end[0]
                )
                exported = metrics_hansen.export_cost_grid_for_routing(
                    list(spec.start),
                    list(spec.end),
                    buffer_km=spec.buffer_km,
                    year=2024,
                    infrastructure_type="road",
                    routing_scale=spec.routing_scale_m,
                    include_slope=True,
                    include_components=True,
                )
                grid = route_local.create_cost_grid_from_gee(
                    exported["cost_image"],
                    exported["corridor_geometry"],
                    scale=int(exported["scale"]),
                    bounds=exported["bounds"],
                )
                res = route_local.compute_preset_routes(
                    grid,
                    list(spec.start),
                    list(spec.end),
                    infrastructure_type="road",
                    auto_knee=True,
                )
                fastest = res["fastest"]
                balanced = res["balanced"]
                greenest = res["greenest"]

                # B2 distance sanity
                fastest_km = float(fastest["distanceKm"])
                balanced_km = float(balanced["distanceKm"])
                greenest_km = float(greenest["distanceKm"])
                self.assertGreater(fastest_km, 0.0)
                self.assertGreaterEqual(fastest_km, 0.80 * haversine_km)
                self.assertLessEqual(fastest_km, 2.00 * haversine_km)

                # W2 3-preset differentiation & monotonic distance/forest ordering
                self.assertEqual(fastest["forestWeight"], 0.0)
                self.assertEqual(greenest["forestWeight"], 10.0)
                self.assertGreater(balanced["forestWeight"], 0.0)
                self.assertLessEqual(balanced["forestWeight"], 20.0)
                self.assertLessEqual(fastest_km, balanced_km)
                self.assertLessEqual(balanced_km, greenest_km)
                self.assertGreaterEqual(
                    float(fastest["forestCrossedHa"]),
                    float(balanced["forestCrossedHa"]),
                )
                self.assertGreaterEqual(
                    float(balanced["forestCrossedHa"]),
                    float(greenest["forestCrossedHa"]),
                )
                if float(fastest["forestCrossedHa"]) > 0.0:
                    self.assertNotEqual(
                        fastest["geometry"]["coordinates"],
                        greenest["geometry"]["coordinates"],
                    )


if __name__ == "__main__":
    unittest.main()
