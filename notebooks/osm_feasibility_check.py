"""
Phase 15 Feasibility Gate (E1, E2, E3) — OSM Existing Roads & Rails Check.

Evaluates whether OpenStreetMap (OSM) major roads and railways can be:
- E1: Queried for a South India corridor via Overpass API with available packages.
- E2: Rasterized onto a 100 m EPSG:4326 CostGrid (~200x200 to 450x450) with a
  0.2x-0.5x cost discount using pure numpy (no rasterio/shapely/osmnx required).
- E3: Routed with 8-connected Dijkstra on a 200x200 (20 km @ 100 m) grid within
  the <10 s target using `scripts/route_local.py`.

Runs in: Local
    Overpass HTTP querying, pure-numpy line rasterization, and local Dijkstra/A*
    benchmarking run locally alongside `scripts/route_local.py` (OSM vector data
    is external to GEE, and local routing is already documented in `docs/local-steps.md`).
"""

from __future__ import annotations

import importlib.util
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from route_local import CostGrid, RoutingConfig, dijkstra_shortest_path  # noqa: E402

# Test corridor bbox in South India (Kerala-Tuticorin / Shencottah-Tenkasi gap)
# [min_lon, min_lat, max_lon, max_lat] in EPSG:4326 (~33 km x 28 km)
TEST_BBOX: Tuple[float, float, float, float] = (77.00, 8.80, 77.30, 9.05)
OVERPASS_URLS: Tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def check_installed_packages(names: Sequence[Tuple[str, str]]) -> Dict[str, Optional[str]]:
    """Return installed version string (or None) for each (dist_name, import_name) pair."""
    from importlib import metadata

    status: Dict[str, Optional[str]] = {}
    for dist_name, import_name in names:
        spec = importlib.util.find_spec(import_name)
        if spec is None:
            status[dist_name] = None
            continue
        try:
            status[dist_name] = metadata.version(dist_name)
        except metadata.PackageNotFoundError:
            status[dist_name] = "installed (version unknown)"
    return status


def query_overpass_corridor(
    bbox: Tuple[float, float, float, float] = TEST_BBOX,
    timeout_s: int = 25,
) -> Dict[str, Any]:
    """
    E1: Query Overpass API for motorway/trunk/primary/secondary roads and rail lines.

    Args:
        bbox: (min_lon, min_lat, max_lon, max_lat) in EPSG:4326.
        timeout_s: HTTP and Overpass query timeout in seconds.
    """
    min_lon, min_lat, max_lon, max_lat = bbox
    south, west, north, east = min_lat, min_lon, max_lat, max_lon
    query = (
        f"[out:json][timeout:{timeout_s}];"
        "("
        f'way["highway"~"^(motorway|trunk|primary|secondary)$"]({south},{west},{north},{east});'
        f'way["railway"="rail"]({south},{west},{north},{east});'
        ");"
        "out geom;"
    )

    headers = {
        "User-Agent": "ForestWatch-FeasibilityCheck/0.1 (BMSIT&M BCSP508)",
        "Accept": "application/json",
    }
    attempts: List[Dict[str, Any]] = []
    for url in OVERPASS_URLS:
        t0 = time.perf_counter()
        try:
            resp = requests.post(url, data={"data": query}, headers=headers, timeout=timeout_s + 5)
            elapsed = time.perf_counter() - t0
            if resp.status_code != 200:
                attempts.append({
                    "url": url,
                    "status_code": resp.status_code,
                    "elapsed_s": round(elapsed, 3),
                    "error": f"HTTP {resp.status_code}: {resp.text[:200]}",
                })
                continue
            try:
                payload = resp.json()
            except ValueError as exc:
                attempts.append({
                    "url": url,
                    "status_code": resp.status_code,
                    "elapsed_s": round(elapsed, 3),
                    "error": f"{type(exc).__name__}: {exc} | body={resp.text[:160]!r}",
                })
                continue
            elements = payload.get("elements", [])
            tag_counts: Dict[str, int] = {}
            lines: List[List[Tuple[float, float]]] = []
            for elem in elements:
                if elem.get("type") != "way":
                    continue
                tags = elem.get("tags", {})
                if "highway" in tags:
                    key = f"highway={tags['highway']}"
                elif "railway" in tags:
                    key = f"railway={tags['railway']}"
                else:
                    key = "other"
                tag_counts[key] = tag_counts.get(key, 0) + 1
                geom = elem.get("geometry", [])
                if len(geom) >= 2:
                    lines.append([(float(pt["lon"]), float(pt["lat"])) for pt in geom])

            return {
                "ok": True,
                "url": url,
                "elapsed_s": round(elapsed, 3),
                "bytes": len(resp.content),
                "element_count": len(elements),
                "line_count": len(lines),
                "tag_counts": tag_counts,
                "lines": lines,
                "attempts": attempts,
            }
        except Exception as exc:  # noqa: BLE001
            elapsed = time.perf_counter() - t0
            attempts.append({
                "url": url,
                "status_code": None,
                "elapsed_s": round(elapsed, 3),
                "error": f"{type(exc).__name__}: {exc}",
            })

    return {
        "ok": False,
        "url": None,
        "elapsed_s": sum(float(a["elapsed_s"]) for a in attempts),
        "bytes": 0,
        "element_count": 0,
        "line_count": 0,
        "tag_counts": {},
        "lines": [],
        "attempts": attempts,
    }


def _supercover_cells(r0: int, c0: int, r1: int, c1: int) -> List[Tuple[int, int]]:
    """Supercover grid traversal between (r0, c0) and (r1, c1) without corner gaps."""
    cells: List[Tuple[int, int]] = [(r0, c0)]
    dr = abs(r1 - r0)
    dc = abs(c1 - c0)
    sr = 1 if r1 > r0 else -1
    sc = 1 if c1 > c0 else -1
    r, c = r0, c0
    if dr == 0 and dc == 0:
        return cells
    err = dr - dc
    dr2 = dr * 2
    dc2 = dc * 2
    for _ in range(dr + dc):
        if r == r1 and c == c1:
            break
        if err > 0:
            r += sr
            err -= dc2
        elif err < 0:
            c += sc
            err += dr2
        else:
            cells.append((r + sr, c))
            cells.append((r, c + sc))
            r += sr
            c += sc
        cells.append((r, c))
    return cells


def rasterize_lines_numpy(
    lines: Sequence[Sequence[Tuple[float, float]]],
    shape: Tuple[int, int],
    transform: List[float],
) -> np.ndarray:
    """
    E2: Rasterize EPSG:4326 polylines onto a boolean 2D numpy mask via pure numpy.

    Args:
        lines: Sequence of [(lon, lat), ...] polylines.
        shape: (height, width) of target grid.
        transform: Affine transform [x_res, 0, x_min, 0, -y_res, y_max].
    """
    height, width = shape
    x_res = abs(transform[0])
    y_res = abs(transform[4])
    x_min = transform[2]
    y_max = transform[5]

    mask = np.zeros((height, width), dtype=bool)
    for line in lines:
        if len(line) < 2:
            continue
        for idx in range(len(line) - 1):
            lon0, lat0 = line[idx]
            lon1, lat1 = line[idx + 1]
            c0 = int((lon0 - x_min) / x_res)
            r0 = int((y_max - lat0) / y_res)
            c1 = int((lon1 - x_min) / x_res)
            r1 = int((y_max - lat1) / y_res)
            for rr, cc in _supercover_cells(r0, c0, r1, c1):
                if 0 <= rr < height and 0 <= cc < width:
                    mask[rr, cc] = True
    return mask


def make_synthetic_lines(bbox: Tuple[float, float, float, float]) -> List[List[Tuple[float, float]]]:
    """Generate synthetic corridor polylines within bbox when offline."""
    min_lon, min_lat, max_lon, max_lat = bbox
    dlon = max_lon - min_lon
    dlat = max_lat - min_lat
    return [
        [
            (min_lon + 0.05 * dlon, min_lat + 0.20 * dlat),
            (min_lon + 0.45 * dlon, min_lat + 0.35 * dlat),
            (min_lon + 0.95 * dlon, min_lat + 0.80 * dlat),
        ],
        [
            (min_lon + 0.10 * dlon, min_lat + 0.85 * dlat),
            (min_lon + 0.50 * dlon, min_lat + 0.50 * dlat),
            (min_lon + 0.90 * dlon, min_lat + 0.15 * dlat),
        ],
    ]


def build_synthetic_grid(
    size: int = 200,
    scale_m: int = 100,
    bbox: Tuple[float, float, float, float] = TEST_BBOX,
    lines: Optional[Sequence[Sequence[Tuple[float, float]]]] = None,
    discount_factor: float = 0.3,
) -> Tuple[CostGrid, np.ndarray, float]:
    """
    Build a synthetic (size x size) 100m EPSG:4326 CostGrid with forest/water barriers
    and an existing-infrastructure discount mask.
    """
    min_lon, min_lat, max_lon, max_lat = bbox
    mid_lat = (min_lat + max_lat) / 2.0
    m_per_deg_lat = 111320.0
    m_per_deg_lon = 111320.0 * math.cos(math.radians(mid_lat))
    x_res = scale_m / m_per_deg_lon
    y_res = scale_m / m_per_deg_lat
    transform = [x_res, 0.0, min_lon, 0.0, -y_res, min_lat + size * y_res]
    actual_bbox = (min_lon, min_lat, min_lon + size * x_res, min_lat + size * y_res)

    rng = np.random.default_rng(42)
    base_cost = rng.uniform(1.0, 5.0, size=(size, size)).astype(np.float32)
    # Dense forest belt across middle of corridor (cost 40-90)
    base_cost[int(size * 0.25):int(size * 0.75), int(size * 0.15):int(size * 0.85)] = (
        rng.uniform(40.0, 90.0, size=(int(size * 0.50), int(size * 0.70))).astype(np.float32)
    )
    slope_deg = rng.uniform(0.0, 18.0, size=(size, size)).astype(np.float32)

    corridor_lines = list(lines) if lines is not None else make_synthetic_lines(actual_bbox)
    t0 = time.perf_counter()
    infra_mask = rasterize_lines_numpy(corridor_lines, (size, size), transform)
    rasterize_s = time.perf_counter() - t0

    # Apply 0.2-0.5x discount on existing infrastructure cells (clamped >= 1.0 or raw)
    discounted_cost = np.where(infra_mask, np.maximum(1.0, base_cost * discount_factor), base_cost)
    grid = CostGrid(discounted_cost.astype(np.float32), transform, crs="EPSG:4326", slope_data=slope_deg)
    return grid, infra_mask, rasterize_s


def benchmark_routing(grid: CostGrid, use_astar: bool) -> Dict[str, Any]:
    """E3: Benchmark 8-connected Dijkstra or A* from corner to corner on CostGrid."""
    config = RoutingConfig(
        resolution_m=100,
        max_gradient_deg=30.0,
        corridor_width_m=60.0,
        use_astar=use_astar,
        diagonal_movement=True,
        enforce_max_gradient=True,
    )
    start = (5, 5)
    goal = (grid.height - 6, grid.width - 6)
    t0 = time.perf_counter()
    path, total_cost = dijkstra_shortest_path(grid, start, goal, config)
    elapsed = time.perf_counter() - t0
    return {
        "algorithm": "A*" if use_astar else "Dijkstra",
        "grid_shape": f"{grid.height}x{grid.width}",
        "elapsed_s": round(elapsed, 4),
        "path_len_cells": len(path),
        "total_cost": round(float(total_cost), 2),
    }


def main() -> None:
    """Run E1, E2, and E3 feasibility checks and print observed results."""
    print("=== E1: Installed Packages ===")
    pkgs = check_installed_packages([
        ("requests", "requests"),
        ("numpy", "numpy"),
        ("networkx", "networkx"),
        ("earthengine-api", "ee"),
        ("osmnx", "osmnx"),
        ("shapely", "shapely"),
        ("rasterio", "rasterio"),
        ("geopandas", "geopandas"),
    ])
    for name, ver in pkgs.items():
        print(f"  {name}: {ver if ver is not None else 'NOT INSTALLED'}")

    print("\n=== E1: Overpass API Query (South India Corridor) ===")
    print(f"  bbox (EPSG:4326): {TEST_BBOX}")
    osm_res = query_overpass_corridor(TEST_BBOX)
    print(f"  ok: {osm_res['ok']} | url: {osm_res['url']} | elapsed_s: {osm_res['elapsed_s']}")
    print(f"  bytes: {osm_res['bytes']} | elements: {osm_res['element_count']} | lines: {osm_res['line_count']}")
    print(f"  tag_counts: {osm_res['tag_counts']}")
    if osm_res["attempts"]:
        print(f"  failed_attempts: {osm_res['attempts']}")

    print("\n=== E2: Pure-Numpy Rasterization & Discount Mask (100m EPSG:4326) ===")
    lines_for_grid = osm_res["lines"] if osm_res["ok"] and osm_res["lines"] else None
    source_label = "live Overpass OSM lines" if lines_for_grid is not None else "synthetic fallback lines (E1 offline/unavailable)"
    print(f"  line_source: {source_label}")

    for size in (200, 450):
        grid, infra_mask, rast_s = build_synthetic_grid(
            size=size, scale_m=100, bbox=TEST_BBOX, lines=lines_for_grid, discount_factor=0.3
        )
        pct = float(np.mean(infra_mask) * 100.0)
        print(
            f"  grid {size}x{size}: rasterize_s={rast_s:.4f}s | "
            f"infra_cells={int(np.sum(infra_mask))} ({pct:.2f}%) | "
            f"min_cost={grid.min_cost:.2f}"
        )

    print("\n=== E3: 8-Connected Routing Benchmark (200x200 @ 100m = 20km x 20km) ===")
    grid_200, _, _ = build_synthetic_grid(
        size=200, scale_m=100, bbox=TEST_BBOX, lines=lines_for_grid, discount_factor=0.3
    )
    res_dijkstra = benchmark_routing(grid_200, use_astar=False)
    res_astar = benchmark_routing(grid_200, use_astar=True)
    print(f"  Dijkstra: {res_dijkstra}")
    print(f"  A*      : {res_astar}")


if __name__ == "__main__":
    main()
