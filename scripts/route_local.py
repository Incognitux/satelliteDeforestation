"""
Local Least-Cost Path Routing — Dijkstra/A* on bounded exported cost grids.

This module implements pixel-level least-cost path routing and corridor-penalized
alternative route generation by:
1. Pulling a small bounded cost/slope grid from GEE via `sampleRectangle`
   (`metrics_hansen.export_cost_grid_for_routing`, capped at 262,144 pixels)
2. Running A*/Dijkstra locally with engineering constraints (`max_gradient_deg`,
   `corridor_width_m`, cost weights) and cost-aware line-of-sight smoothing
3. Generating at least one genuinely distinct alternative route via corridor
   penalization around the primary path

Runs in: Local
    Local execution is required because:
    - GEE `sampleRectangle` enforces a hard 262,144-pixel cap (restricting
      transferred arrays to small corridor bounding boxes).
    - GEE `ee.Image.cumulativeCost` hits a ~100 km distance/memory limit, lacks
      backlink path reconstruction in this pipeline, and cannot express
      engineering constraints (`max_gradient_deg`, `corridor_width_m`, or
      iterative corridor-penalized alternative routes).
    See `docs/local-steps.md` for the approved boundary record.
    Note: `compute_route_gee_hansen` in this module runs in GEE as the >=100 km
    detour fallback.
"""

import heapq
import math
import ee
import numpy as np
from dataclasses import dataclass, replace
from typing import List, Dict, Any, Tuple, Optional, Set, Sequence, cast

from metrics_hansen import SRTM_DEM

DEFAULT_FOREST_COST_THRESHOLD: float = 29.0
DEFAULT_TRADEOFF_WEIGHTS: List[float] = [0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0]

_RAIL_INFRA_CONFIG: Dict[str, Any] = {
    'max_gradient_deg': 2.0,
    'corridor_width_m': 30.0,
    'slope_weight': 1.5,
    'protected_weight': 2.0,
    'river_weight': 2.0,
    'default_forest_weight': 2.5,
}

INFRASTRUCTURE_CONFIGS: Dict[str, Dict[str, Any]] = {
    'road': {
        'max_gradient_deg': 30.0,
        'corridor_width_m': 60.0,
        'slope_weight': 0.5,
        'protected_weight': 2.0,
        'river_weight': 1.0,
        'default_forest_weight': 2.5,
    },
    'rail': dict(_RAIL_INFRA_CONFIG),
    'railway': dict(_RAIL_INFRA_CONFIG),
    'pipeline': {
        'max_gradient_deg': 25.0,
        'corridor_width_m': 20.0,
        'slope_weight': 0.4,
        'protected_weight': 2.0,
        'river_weight': 1.5,
        'default_forest_weight': 2.5,
    },
    'transmission': {
        'max_gradient_deg': 35.0,
        'corridor_width_m': 40.0,
        'slope_weight': 0.3,
        'protected_weight': 2.0,
        'river_weight': 0.5,
        'default_forest_weight': 2.5,
    },
}

ROUTE_PRESETS: Dict[str, Dict[str, Any]] = {
    'fastest': {
        'label': 'Fastest (Terrain Only)',
        'forest_weight': 0.0,
        'ignore_ecology': True,
    },
    'balanced': {
        'label': 'Balanced (Recommended)',
        'forest_weight': 2.5,
        'ignore_ecology': False,
    },
    'greenest': {
        'label': 'Greenest (Forest Avoidance)',
        'forest_weight': 10.0,
        'ignore_ecology': False,
    },
}


@dataclass
class RoutingConfig:
    """Configuration for local least-cost path routing."""
    # Grid resolution (meters per pixel)
    resolution_m: int = 30

    # Infrastructure parameters
    max_gradient_deg: float = 30.0  # Maximum allowed slope (degrees)
    min_curve_radius_m: float = 100.0  # Minimum curve radius for rail
    corridor_width_m: float = 30.0  # Construction corridor width

    # Cost weights
    forest_weight: float = 1.0
    slope_weight: float = 0.5
    protected_weight: float = 2.0
    river_weight: float = 10.0

    # Presets / baseline control
    ignore_ecology: bool = False  # True for B1 Fastest terrain-only baseline
    preset: Optional[str] = None

    # Algorithm
    use_astar: bool = True  # A* with admissible heuristic vs pure Dijkstra
    diagonal_movement: bool = True  # 8-connected vs 4-connected

    # Engineering constraints
    enforce_max_gradient: bool = True
    enforce_curve_radius: bool = False  # Reserved for future curvature checks


def get_routing_config(
    infrastructure_type: str = 'road',
    preset: Optional[str] = None,
    forest_weight: Optional[float] = None,
    resolution_m: int = 30,
    use_astar: bool = True,
    diagonal_movement: bool = True,
    enforce_max_gradient: bool = True,
) -> RoutingConfig:
    """
    Build a `RoutingConfig` from `INFRASTRUCTURE_CONFIGS` and optional `ROUTE_PRESETS`.

    Args:
        infrastructure_type: "road", "rail", "railway", "pipeline", or "transmission"
        preset: Optional preset name ("fastest", "balanced", "greenest")
        forest_weight: Optional explicit forest weight overriding preset/infra default
        resolution_m: Grid cell resolution in meters
        use_astar: Enable admissible A* heuristic
        diagonal_movement: Enable 8-connected neighbor traversal
        enforce_max_gradient: Reject cells exceeding `max_gradient_deg`

    Returns:
        Configured RoutingConfig instance
    """
    infra_key = (infrastructure_type or 'road').strip().lower()
    infra = INFRASTRUCTURE_CONFIGS.get(infra_key, INFRASTRUCTURE_CONFIGS['road'])

    preset_key: Optional[str] = None
    ignore_ecology = False
    resolved_fw = float(infra['default_forest_weight'])

    if preset is not None:
        preset_key = preset.strip().lower()
        if preset_key not in ROUTE_PRESETS:
            raise ValueError(f"Unknown route preset: {preset!r}")
        preset_cfg = ROUTE_PRESETS[preset_key]
        ignore_ecology = bool(preset_cfg['ignore_ecology'])
        resolved_fw = float(preset_cfg['forest_weight'])

    if forest_weight is not None:
        resolved_fw = float(forest_weight)

    return RoutingConfig(
        resolution_m=int(resolution_m),
        max_gradient_deg=float(infra['max_gradient_deg']),
        corridor_width_m=float(infra['corridor_width_m']),
        forest_weight=resolved_fw,
        slope_weight=float(infra['slope_weight']),
        protected_weight=float(infra['protected_weight']),
        river_weight=float(infra['river_weight']),
        ignore_ecology=ignore_ecology,
        preset=preset_key,
        use_astar=use_astar,
        diagonal_movement=diagonal_movement,
        enforce_max_gradient=enforce_max_gradient,
    )


class CostGrid:
    """Wrapper for 2D cost (and optional slope/component) grid arrays with geospatial metadata."""

    def __init__(
        self,
        data: np.ndarray,
        transform: List[float],
        crs: str = 'EPSG:4326',
        nodata: float = 0.0,
        slope_data: Optional[np.ndarray] = None,
        forest_data: Optional[np.ndarray] = None,
        protected_data: Optional[np.ndarray] = None,
        water_data: Optional[np.ndarray] = None,
        penalty_data: Optional[np.ndarray] = None,
    ):
        """
        Args:
            data: 2D numpy array of traversal costs (>= 1.0 for valid pixels)
            transform: Affine transform [x_res, 0, x_min, 0, -y_res, y_max]
            crs: Coordinate reference system
            nodata: No-data value
            slope_data: Optional 2D numpy array of terrain slope in degrees
            forest_data: Optional 2D numpy array of excess forest cost (>= 0)
            protected_data: Optional 2D numpy array of WDPA protected area cost (>= 0)
            water_data: Optional 2D numpy array of water crossing cost (>= 0)
            penalty_data: Optional 2D numpy array of extra corridor penalties (>= 0)
        """
        self.data = data.astype(np.float32)
        self.transform = transform
        self.crs = crs
        self.nodata = nodata
        self.height, self.width = self.data.shape
        self.slope_data = slope_data.astype(np.float32) if slope_data is not None else None
        self.forest_data = forest_data.astype(np.float32) if forest_data is not None else None
        self.protected_data = protected_data.astype(np.float32) if protected_data is not None else None
        self.water_data = water_data.astype(np.float32) if water_data is not None else None
        self.penalty_data = penalty_data.astype(np.float32) if penalty_data is not None else None

        # Extract resolution and bounds
        self.x_res = abs(transform[0])
        self.y_res = abs(transform[4])
        self.x_min = transform[2]
        self.y_max = transform[5]
        self.x_max = self.x_min + self.width * self.x_res
        self.y_min = self.y_max - self.height * self.y_res

        # Metric cell size & area (ha) in EPSG:4326
        mid_lat = (self.y_min + self.y_max) / 2.0
        m_per_deg_lat = 111320.0
        m_per_deg_lon = max(1e-6, 111320.0 * math.cos(math.radians(mid_lat)))
        cell_w_m = self.x_res * m_per_deg_lon
        cell_h_m = self.y_res * m_per_deg_lat
        self.cell_size_m = max(1e-6, (cell_w_m + cell_h_m) / 2.0)
        self.cell_area_ha = (cell_w_m * cell_h_m) / 10000.0

        # Precompute minimum valid cost (>= 1.0 unless grid uses smaller values)
        valid_mask = (self.data != self.nodata) & (~np.isnan(self.data))
        self.min_cost = float(np.min(self.data[valid_mask])) if np.any(valid_mask) else 1.0

    def clamp_pixel(self, row: int, col: int) -> Tuple[int, int]:
        """Clamp pixel indices to valid array bounds [0, height-1] x [0, width-1]."""
        return (
            max(0, min(int(row), self.height - 1)),
            max(0, min(int(col), self.width - 1))
        )

    def world_to_pixel(self, lon: float, lat: float, clamp: bool = True) -> Tuple[int, int]:
        """Convert world coordinates to pixel indices (row, col), clamping edge pixels by default."""
        col = int((lon - self.x_min) / self.x_res)
        row = int((self.y_max - lat) / self.y_res)
        if clamp:
            return self.clamp_pixel(row, col)
        return row, col

    def pixel_to_world(self, row: int, col: int) -> Tuple[float, float]:
        """Convert pixel indices to world coordinates (lon, lat)."""
        lon = self.x_min + (col + 0.5) * self.x_res
        lat = self.y_max - (row + 0.5) * self.y_res
        return lon, lat

    def is_valid(self, row: int, col: int) -> bool:
        """Check if pixel is within bounds and not nodata."""
        return (0 <= row < self.height and
                0 <= col < self.width and
                self.data[row, col] != self.nodata and
                not np.isnan(self.data[row, col]))

    def get_cost(self, row: int, col: int) -> float:
        """Get cost at pixel, return inf if invalid."""
        if self.is_valid(row, col):
            return float(self.data[row, col])
        return float('inf')

    def _get_optional_band(self, band: Optional[np.ndarray], row: int, col: int, oob_val: float = 0.0) -> float:
        if band is None:
            return 0.0
        if 0 <= row < self.height and 0 <= col < self.width:
            val = float(band[row, col])
            return 0.0 if np.isnan(val) else val
        return oob_val

    def get_slope(self, row: int, col: int) -> float:
        """Get terrain slope in degrees at pixel (0.0 if slope_data not attached)."""
        return self._get_optional_band(self.slope_data, row, col, oob_val=float('inf'))

    def get_forest(self, row: int, col: int) -> float:
        """Get excess forest cost at pixel (0.0 if forest_data not attached)."""
        return self._get_optional_band(self.forest_data, row, col)

    def get_protected(self, row: int, col: int) -> float:
        """Get protected area cost at pixel (0.0 if protected_data not attached)."""
        return self._get_optional_band(self.protected_data, row, col)

    def get_water(self, row: int, col: int) -> float:
        """Get water crossing cost at pixel (0.0 if water_data not attached)."""
        return self._get_optional_band(self.water_data, row, col)

    def is_forest_cell(
        self,
        row: int,
        col: int,
        forest_threshold: float = DEFAULT_FOREST_COST_THRESHOLD
    ) -> bool:
        """Return True if pixel represents dense forest cover."""
        if self.forest_data is not None:
            return self.get_forest(row, col) >= forest_threshold
        return self.is_valid(row, col) and self.get_cost(row, col) >= 30.0


def _extract_optional_band(
    props: Dict[str, Any],
    key: str,
    expected_shape: Tuple[int, int]
) -> Optional[np.ndarray]:
    arr = props.get(key)
    if arr is None:
        return None
    candidate = np.array(arr, dtype=np.float32)
    return candidate if candidate.shape == expected_shape else None


def create_cost_grid_from_gee(
    cost_image: 'ee.Image',
    geometry: 'ee.Geometry',
    scale: int = 30,
    max_pixels: int = 262144,
    bounds: Optional[List[float]] = None,
    crs: str = 'EPSG:4326'
) -> CostGrid:
    """
    Extract cost (and optional slope/component) grid from GEE image in one `sampleRectangle` call.

    Args:
        cost_image: ee.Image with `'cost'` band (and optional `'slope'`, `'forest_cost'`,
            `'protected_cost'`, `'water_cost'` bands)
        geometry: Region to extract
        scale: Resolution in meters
        max_pixels: Maximum pixels allowed by sampleRectangle (262144)
        bounds: Optional precomputed [min_lon, min_lat, max_lon, max_lat] to avoid extra `.getInfo()`
        crs: Output CRS string (default 'EPSG:4326')

    Returns:
        CostGrid object with numpy cost array (and optional band arrays if present)
    """
    cost_image = cost_image.toFloat()

    if bounds is not None and len(bounds) == 4:
        min_lon, min_lat, max_lon, max_lat = [float(v) for v in bounds]
    else:
        geom_bounds = geometry.bounds().getInfo() or {}
        coords = geom_bounds['coordinates'][0]
        lons = [c[0] for c in coords]
        lats = [c[1] for c in coords]
        min_lon, max_lon = min(lons), max(lons)
        min_lat, max_lat = min(lats), max(lats)

    width_deg = max(1e-9, max_lon - min_lon)
    height_deg = max(1e-9, max_lat - min_lat)

    mid_lat = (min_lat + max_lat) / 2.0
    m_per_deg_lat = 111320.0
    m_per_deg_lon = max(1e-6, 111320.0 * math.cos(math.radians(mid_lat)))
    deg_per_pixel_lat = scale / m_per_deg_lat
    deg_per_pixel_lon = scale / m_per_deg_lon

    pixel_width = max(1, int(width_deg / deg_per_pixel_lon))
    pixel_height = max(1, int(height_deg / deg_per_pixel_lat))
    est_pixels = pixel_width * pixel_height

    if est_pixels > max_pixels:
        scale_factor = math.sqrt(est_pixels / max_pixels)
        effective_scale = min(2000, int(math.ceil(scale * scale_factor * 1.1)))
        cost_image = cost_image.reduceResolution(
            reducer=ee.Reducer.mean(),
            maxPixels=65536
        ).reproject(crs=crs, scale=effective_scale)

    # Single sampleRectangle call retrieves all bands ('cost' and optional components)
    sampled = cost_image.sampleRectangle(
        region=geometry,
        defaultValue=1
    ).getInfo() or {}

    props = sampled.get('properties') or {}
    cost_array = props.get('cost', [])
    if not cost_array:
        raise ValueError("No cost data returned from GEE")

    data = np.array(cost_array, dtype=np.float32)
    actual_h, actual_w = data.shape
    shape = (actual_h, actual_w)

    slope_data = _extract_optional_band(props, 'slope', shape)
    forest_data = _extract_optional_band(props, 'forest_cost', shape)
    protected_data = _extract_optional_band(props, 'protected_cost', shape)
    water_data = _extract_optional_band(props, 'water_cost', shape)

    # Compute exact affine transform from actual array shape and region bounds
    x_res = width_deg / actual_w
    y_res = height_deg / actual_h
    transform = [x_res, 0.0, min_lon, 0.0, -y_res, max_lat]

    return CostGrid(
        data,
        transform,
        crs,
        nodata=0.0,
        slope_data=slope_data,
        forest_data=forest_data,
        protected_data=protected_data,
        water_data=water_data,
    )


def _corridor_radius_px(config: RoutingConfig) -> int:
    """Compute discrete corridor footprint half-width in pixels."""
    if config.corridor_width_m > config.resolution_m and config.resolution_m > 0:
        return min(2, int(round((config.corridor_width_m / 2.0) / config.resolution_m)))
    return 0


def _corridor_footprint_cost(
    row: int,
    col: int,
    grid: CostGrid,
    radius_px: int
) -> float:
    """Compute effective cost incorporating neighboring cells within corridor half-width."""
    center_cost = grid.get_cost(row, col)
    if radius_px <= 0:
        return center_cost

    max_neighbor = center_cost
    for dr in range(-radius_px, radius_px + 1):
        for dc in range(-radius_px, radius_px + 1):
            if dr == 0 and dc == 0:
                continue
            nr, nc = row + dr, col + dc
            if grid.is_valid(nr, nc):
                c = grid.get_cost(nr, nc)
                if c > max_neighbor:
                    max_neighbor = c
    return 0.6 * center_cost + 0.4 * max_neighbor


def _pixel_eco_base_cost(row: int, col: int, grid: CostGrid, config: RoutingConfig) -> float:
    """Compute unsmoothed composed ecological cost (>= 1.0) for a multi-band CostGrid cell."""
    return (
        1.0
        + max(0.0, grid.get_forest(row, col)) * config.forest_weight
        + max(0.0, grid.get_protected(row, col)) * config.protected_weight
        + max(0.0, grid.get_water(row, col)) * config.river_weight
    )


def _cell_traversal_cost(
    row: int,
    col: int,
    grid: CostGrid,
    config: RoutingConfig,
    radius_px: int
) -> float:
    """Compute per-pixel traversal weight matching `_compute_cell_cost_grid`."""
    if config.ignore_ecology:
        weighted_cost = 1.0
    elif grid.forest_data is not None:
        center_eco = _pixel_eco_base_cost(row, col, grid, config)
        if radius_px > 0:
            max_nb = center_eco
            for dr in range(-radius_px, radius_px + 1):
                for dc in range(-radius_px, radius_px + 1):
                    if dr == 0 and dc == 0:
                        continue
                    nr, nc = row + dr, col + dc
                    if grid.is_valid(nr, nc):
                        c = _pixel_eco_base_cost(nr, nc, grid, config)
                        if c > max_nb:
                            max_nb = c
            weighted_cost = 0.6 * center_eco + 0.4 * max_nb
        else:
            weighted_cost = center_eco
    else:
        raw_cost = _corridor_footprint_cost(row, col, grid, radius_px)
        weighted_cost = 1.0 + max(0.0, raw_cost - 1.0) * config.forest_weight

    if grid.slope_data is not None and config.slope_weight > 0:
        slope_deg = grid.get_slope(row, col)
        weighted_cost += config.slope_weight * (max(0.0, slope_deg) / 45.0) * 10.0

    if grid.penalty_data is not None and 0 <= row < grid.height and 0 <= col < grid.width:
        weighted_cost += max(0.0, float(grid.penalty_data[row, col]))

    return max(1.0, weighted_cost)


def _max_filter_2d(arr: np.ndarray, valid_mask: np.ndarray, radius: int) -> np.ndarray:
    """Vectorized neighborhood max over valid pixels within [-radius, radius]."""
    h, w = arr.shape
    safe_arr = np.where(valid_mask, arr, -np.inf).astype(np.float32)
    padded = np.pad(safe_arr, pad_width=radius, mode='constant', constant_values=-np.inf)
    out = safe_arr.copy()
    for dr in range(-radius, radius + 1):
        for dc in range(-radius, radius + 1):
            if dr == 0 and dc == 0:
                continue
            r0 = radius + dr
            c0 = radius + dc
            np.maximum(out, padded[r0:r0 + h, c0:c0 + w], out=out)
    return np.where(valid_mask, out, arr)


def _compute_cell_cost_grid(
    grid: CostGrid,
    config: RoutingConfig
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Precompute 2D traversal cost array and walkable boolean mask for fast A*/Dijkstra.

    Returns:
        (cell_cost_2d, walkable_mask_2d)
    """
    data_valid = (grid.data != grid.nodata) & (~np.isnan(grid.data))
    walkable = data_valid.copy()

    slope_clean: Optional[np.ndarray] = None
    if grid.slope_data is not None:
        slope_clean = np.nan_to_num(grid.slope_data, nan=0.0).astype(np.float32)
        if config.enforce_max_gradient:
            walkable &= (slope_clean <= config.max_gradient_deg)

    radius_px = _corridor_radius_px(config)

    if config.ignore_ecology:
        cell_cost = np.ones((grid.height, grid.width), dtype=np.float32)
    elif grid.forest_data is not None:
        eco = np.ones((grid.height, grid.width), dtype=np.float32)
        eco += np.maximum(0.0, np.nan_to_num(grid.forest_data, nan=0.0)) * float(config.forest_weight)
        if grid.protected_data is not None:
            eco += np.maximum(0.0, np.nan_to_num(grid.protected_data, nan=0.0)) * float(config.protected_weight)
        if grid.water_data is not None:
            eco += np.maximum(0.0, np.nan_to_num(grid.water_data, nan=0.0)) * float(config.river_weight)
        if radius_px > 0:
            max_nb = _max_filter_2d(eco, data_valid, radius_px)
            cell_cost = (0.6 * eco + 0.4 * max_nb).astype(np.float32)
        else:
            cell_cost = eco
    else:
        if radius_px > 0:
            max_nb = _max_filter_2d(grid.data, data_valid, radius_px)
            raw_cost = (0.6 * grid.data + 0.4 * max_nb).astype(np.float32)
        else:
            raw_cost = grid.data
        cell_cost = (1.0 + np.maximum(0.0, raw_cost - 1.0) * float(config.forest_weight)).astype(np.float32)

    if slope_clean is not None and config.slope_weight > 0:
        cell_cost = cell_cost + (
            float(config.slope_weight) * (np.maximum(0.0, slope_clean) / 45.0) * 10.0
        ).astype(np.float32)

    if grid.penalty_data is not None:
        cell_cost = cell_cost + np.maximum(0.0, grid.penalty_data).astype(np.float32)

    np.maximum(cell_cost, 1.0, out=cell_cost)
    return cell_cost, walkable


def get_neighbors(
    row: int,
    col: int,
    grid: CostGrid,
    config: RoutingConfig
) -> List[Tuple[int, int, float]]:
    """
    Get valid neighbors for a pixel with movement costs and engineering constraints.

    Enforces:
    - `config.max_gradient_deg` when `config.enforce_max_gradient` and `grid.slope_data` is set
    - `config.corridor_width_m` lateral footprint when corridor exceeds pixel resolution
    - `config.ignore_ecology` (B1 terrain-only baseline) vs composed band weights vs legacy cost

    Returns list of (neighbor_row, neighbor_col, movement_cost)
    """
    neighbors: List[Tuple[int, int, float]] = []

    directions = [
        (-1, 0, 1.0),
        (1, 0, 1.0),
        (0, -1, 1.0),
        (0, 1, 1.0),
    ]

    if config.diagonal_movement:
        diag_cost = math.sqrt(2)
        directions.extend([
            (-1, -1, diag_cost),
            (-1, 1, diag_cost),
            (1, -1, diag_cost),
            (1, 1, diag_cost),
        ])

    radius_px = _corridor_radius_px(config)
    enforce_slope = config.enforce_max_gradient and (grid.slope_data is not None)

    for dr, dc, move_cost in directions:
        nr, nc = row + dr, col + dc
        if not grid.is_valid(nr, nc):
            continue

        if enforce_slope and grid.get_slope(nr, nc) > config.max_gradient_deg:
            continue

        weighted_cost = _cell_traversal_cost(nr, nc, grid, config, radius_px)
        neighbors.append((nr, nc, weighted_cost * move_cost))

    return neighbors


def heuristic(row: int, col: int, goal_row: int, goal_col: int, grid: CostGrid) -> float:
    """
    Admissible A* heuristic scaled to pixel step cost (`world_distance / pixel_size_m * min_cost`).
    """
    lon1, lat1 = grid.pixel_to_world(row, col)
    lon2, lat2 = grid.pixel_to_world(goal_row, goal_col)

    lat_rad = math.radians((lat1 + lat2) / 2.0)
    m_per_deg_lon = max(1e-6, 111320.0 * math.cos(lat_rad))
    m_per_deg_lat = 110540.0

    dx_m = (lon2 - lon1) * m_per_deg_lon
    dy_m = (lat2 - lat1) * m_per_deg_lat
    dist_m = math.hypot(dx_m, dy_m)

    px_size_m = max(1e-6, max(grid.x_res * m_per_deg_lon, grid.y_res * m_per_deg_lat))
    min_cost = min(1.0, grid.min_cost) if grid.min_cost > 0 else 1.0
    return (dist_m / px_size_m) * min_cost


def _clamp_edge_pixel(row: int, col: int, grid: CostGrid) -> Tuple[int, int]:
    """Clamp pixels sitting just on the boundary (-1 or width/height) inside valid bounds."""
    if -1 <= row <= grid.height and -1 <= col <= grid.width:
        return grid.clamp_pixel(row, col)
    return row, col


def dijkstra_shortest_path(
    grid: CostGrid,
    start: Tuple[int, int],
    goal: Tuple[int, int],
    config: RoutingConfig
) -> Tuple[List[Tuple[int, int]], float]:
    """
    Find shortest path using precomputed cost arrays with Dijkstra or A*.

    Args:
        grid: CostGrid object
        start: (row, col) start pixel
        goal: (row, col) goal pixel
        config: RoutingConfig

    Returns:
        (path as list of (row, col), total_cost)
    """
    start_row, start_col = _clamp_edge_pixel(start[0], start[1], grid)
    goal_row, goal_col = _clamp_edge_pixel(goal[0], goal[1], grid)

    if not grid.is_valid(start_row, start_col):
        raise ValueError(f"Start pixel ({start_row}, {start_col}) is invalid")
    if not grid.is_valid(goal_row, goal_col):
        raise ValueError(f"Goal pixel ({goal_row}, {goal_col}) is invalid")

    h_rows, w_cols = grid.height, grid.width
    cell_cost_2d, walkable_2d = _compute_cell_cost_grid(grid, config)
    cost_flat = cell_cost_2d.ravel().tolist()
    walkable_flat = walkable_2d.ravel().tolist()

    start_idx = start_row * w_cols + start_col
    goal_idx = goal_row * w_cols + goal_col

    if not walkable_flat[start_idx] or not walkable_flat[goal_idx]:
        return [], float('inf')

    directions: List[Tuple[int, int, float]] = [
        (-1, 0, 1.0),
        (1, 0, 1.0),
        (0, -1, 1.0),
        (0, 1, 1.0),
    ]
    if config.diagonal_movement:
        diag_cost = math.sqrt(2.0)
        directions.extend([
            (-1, -1, diag_cost),
            (-1, 1, diag_cost),
            (1, -1, diag_cost),
            (1, 1, diag_cost),
        ])

    use_astar = config.use_astar
    if use_astar:
        lat_rad = math.radians((grid.y_min + grid.y_max) / 2.0)
        m_per_deg_lon = max(1e-6, 111320.0 * math.cos(lat_rad))
        m_per_deg_lat = 110540.0
        cos_min = min(
            abs(math.cos(math.radians(grid.y_min))),
            abs(math.cos(math.radians(grid.y_max))),
        )
        step_x_m = grid.x_res * max(1e-6, 111320.0 * cos_min)
        step_y_m = grid.y_res * m_per_deg_lat
        px_size_m = max(1e-6, max(grid.x_res * m_per_deg_lon, grid.y_res * m_per_deg_lat))
        min_c = min(1.0, grid.min_cost) if grid.min_cost > 0 else 1.0
        h_scale = min_c / px_size_m
        init_h = math.hypot((start_row - goal_row) * step_y_m, (start_col - goal_col) * step_x_m) * h_scale
    else:
        step_x_m = 0.0
        step_y_m = 0.0
        h_scale = 0.0
        init_h = 0.0

    inf = float('inf')
    total_cells = h_rows * w_cols
    g_score = [inf] * total_cells
    g_score[start_idx] = 0.0
    came_from = [-1] * total_cells
    visited = bytearray(total_cells)

    open_set: List[Tuple[float, float, int]] = [(init_h, 0.0, start_idx)]

    while open_set:
        _, g, idx = heapq.heappop(open_set)

        if visited[idx]:
            continue
        visited[idx] = 1

        if idx == goal_idx:
            path: List[Tuple[int, int]] = []
            cur = goal_idx
            while cur != -1:
                path.append((cur // w_cols, cur % w_cols))
                if cur == start_idx:
                    break
                cur = came_from[cur]
            path.reverse()
            return path, g

        row = idx // w_cols
        col = idx % w_cols

        for dr, dc, move_cost in directions:
            nr = row + dr
            nc = col + dc
            if nr < 0 or nr >= h_rows or nc < 0 or nc >= w_cols:
                continue
            n_idx = nr * w_cols + nc
            if visited[n_idx] or not walkable_flat[n_idx]:
                continue

            tentative_g = g + cost_flat[n_idx] * move_cost
            if tentative_g < g_score[n_idx]:
                came_from[n_idx] = idx
                g_score[n_idx] = tentative_g
                if use_astar:
                    h_val = math.hypot((nr - goal_row) * step_y_m, (nc - goal_col) * step_x_m) * h_scale
                    heapq.heappush(open_set, (tentative_g + h_val, tentative_g, n_idx))
                else:
                    heapq.heappush(open_set, (tentative_g, tentative_g, n_idx))

    return [], float('inf')


def path_to_coordinates(path: List[Tuple[int, int]], grid: CostGrid) -> List[List[float]]:
    """Convert pixel path to [lon, lat] coordinates."""
    return [list(grid.pixel_to_world(r, c)) for r, c in path]


def _supercover_line_cells(r0: int, c0: int, r1: int, c1: int) -> List[Tuple[int, int]]:
    """
    Return all grid cells touched by the segment from (r0, c0) to (r1, c1)
    using supercover traversal so diagonal chords never clip through corner barriers.
    """
    cells = [(r0, c0)]
    dr = abs(r1 - r0)
    dc = abs(c1 - c0)
    sr = 1 if r1 > r0 else -1
    sc = 1 if c1 > c0 else -1
    r, c = r0, c0

    if dr == 0 and dc == 0:
        return cells

    n = dr + dc
    err = dr - dc
    dr2 = dr * 2
    dc2 = dc * 2

    for _ in range(n):
        if r == r1 and c == c1:
            break
        if err > 0:
            r += sr
            err -= dc2
        elif err < 0:
            c += sc
            err += dr2
        else:
            # Exact corner crossing: include both orthogonal neighbors to prevent corner cutting
            cells.append((r + sr, c))
            cells.append((r, c + sc))
            r += sr
            c += sc
            err += dr2 - dc2
        cells.append((r, c))

    return cells


def _line_of_sight_safe(
    p1: List[float],
    p2: List[float],
    grid: CostGrid,
    max_allowed_cost: float,
    config: Optional[RoutingConfig],
    cost_array: Optional[np.ndarray] = None
) -> bool:
    """Verify every cell along segment p1->p2 is valid, under gradient cap, and under cost threshold."""
    r0, c0 = grid.world_to_pixel(p1[0], p1[1], clamp=True)
    r1, c1 = grid.world_to_pixel(p2[0], p2[1], clamp=True)
    enforce_slope = config is not None and config.enforce_max_gradient and grid.slope_data is not None
    check_eco_cost = config is None or not config.ignore_ecology

    for r, c in _supercover_line_cells(r0, c0, r1, c1):
        if not grid.is_valid(r, c):
            return False
        if check_eco_cost:
            cell_val = float(cost_array[r, c]) if cost_array is not None else grid.get_cost(r, c)
            if cell_val > max_allowed_cost:
                return False
        if enforce_slope and config is not None and grid.get_slope(r, c) > config.max_gradient_deg:
            return False
    return True


def _deflection_angle_deg(p1: List[float], p2: List[float], p3: List[float]) -> float:
    """Compute exterior turning (deflection) angle at p2 between p1->p2 and p2->p3 (0 deg = straight)."""
    v1x, v1y = p2[0] - p1[0], p2[1] - p1[1]
    v2x, v2y = p3[0] - p2[0], p3[1] - p2[1]
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_a))


def smooth_path(
    coords: List[List[float]],
    grid: Optional[CostGrid] = None,
    max_angle_deg: float = 45.0,
    cost_tolerance: float = 1.25,
    config: Optional[RoutingConfig] = None
) -> List[List[float]]:
    """
    Smooth path using cost-aware line-of-sight pruning (when `grid` is provided)
    and deflection-angle collinear pruning (when `grid` is None).

    When `grid` is supplied, intermediate cells along any shortcut chord are checked
    with supercover grid traversal so the smoothed route never cuts across forest
    patches, steep slopes, or barriers.

    Args:
        coords: List of [lon, lat] coordinates
        grid: Optional CostGrid for cost-aware line-of-sight checks
        max_angle_deg: Deflection angle threshold when `grid` is None (keeps turns > threshold)
        cost_tolerance: Allowed relative cost multiplier along a shortcut vs original subpath
        config: Optional RoutingConfig (for `max_gradient_deg` & `ignore_ecology` checks)

    Returns:
        Smoothed [lon, lat] coordinates
    """
    if len(coords) <= 2:
        return coords

    if grid is None:
        # Pure geometric deflection pruning: keep sharp turns (> max_angle_deg), prune near-collinear points
        smoothed = [coords[0]]
        for i in range(1, len(coords) - 1):
            turn_deg = _deflection_angle_deg(smoothed[-1], coords[i], coords[i + 1])
            if turn_deg > max_angle_deg:
                smoothed.append(coords[i])
        smoothed.append(coords[-1])
        return smoothed

    # Cost-aware greedy line-of-sight string pulling
    cost_array: Optional[np.ndarray] = None
    if config is not None and (grid.forest_data is not None or config.ignore_ecology):
        cost_array, _ = _compute_cell_cost_grid(grid, config)

    vertex_costs: List[float] = []
    for pt in coords:
        r, c = grid.world_to_pixel(pt[0], pt[1], clamp=True)
        if cost_array is not None:
            vertex_costs.append(float(cost_array[r, c]))
        else:
            vertex_costs.append(grid.get_cost(r, c))

    smoothed = [coords[0]]
    i = 0
    n = len(coords)
    max_lookahead = min(n - 1, 150)

    while i < n - 1:
        upper = min(n - 1, i + max_lookahead)
        next_idx = i + 1

        # Scan furthest candidate j down to i + 2
        for j in range(upper, i + 1, -1):
            sub_max_cost = max(vertex_costs[i:j + 1])
            allowed_cost = max(1.0, sub_max_cost) * cost_tolerance
            if _line_of_sight_safe(coords[i], coords[j], grid, allowed_cost, config, cost_array=cost_array):
                next_idx = j
                break

        smoothed.append(coords[next_idx])
        i = next_idx

    return smoothed


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance between two points in km."""
    r_km = 6371.0
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = math.sin(dlat / 2) ** 2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r_km * c


def _path_distance_km(coords: List[List[float]]) -> float:
    """Compute total geodesic distance of a coordinate list in km."""
    total = 0.0
    for i in range(len(coords) - 1):
        total += haversine_distance(
            coords[i][1], coords[i][0],
            coords[i + 1][1], coords[i + 1][0]
        )
    return total


def _evaluate_pixel_path_cost(
    path: List[Tuple[int, int]],
    grid: CostGrid,
    config: RoutingConfig
) -> float:
    """Evaluate path cost on the original unpenalized CostGrid."""
    if len(path) < 2:
        return 0.0
    radius_px = _corridor_radius_px(config)
    total = 0.0
    for i in range(len(path) - 1):
        r0, c0 = path[i]
        r1, c1 = path[i + 1]
        step_dist = math.hypot(r1 - r0, c1 - c0)
        weighted = _cell_traversal_cost(r1, c1, grid, config, radius_px)
        total += weighted * step_dist
    return total


def _penalize_path_corridor(
    base_data: np.ndarray,
    paths_to_penalize: List[List[Tuple[int, int]]],
    start: Tuple[int, int],
    goal: Tuple[int, int],
    radius_px: int,
    penalty_factor: float,
    penalty_additive: float
) -> np.ndarray:
    """Return a copy of `base_data` with a corridor penalty around existing path(s)."""
    penalized = base_data.copy()
    h, w = penalized.shape
    sr, sc = start
    gr, gc = goal
    endpoint_clear_r = max(2, min(radius_px, 3))

    rr, cc = np.ogrid[:h, :w]
    corridor_mask = np.zeros((h, w), dtype=bool)
    r2 = radius_px * radius_px

    for path in paths_to_penalize:
        # Subsample dense path slightly when large for fast masking
        step = max(1, radius_px // 2)
        for idx in range(0, len(path), step):
            pr, pc = path[idx]
            corridor_mask |= ((rr - pr) ** 2 + (cc - pc) ** 2) <= r2
        if path:
            pr, pc = path[-1]
            corridor_mask |= ((rr - pr) ** 2 + (cc - pc) ** 2) <= r2

    # Never penalize immediate start/goal neighborhoods so routes can enter/exit cleanly
    ep_r2 = endpoint_clear_r * endpoint_clear_r
    endpoint_mask = (((rr - sr) ** 2 + (cc - sc) ** 2) <= ep_r2) | (
        ((rr - gr) ** 2 + (cc - gc) ** 2) <= ep_r2
    )
    apply_mask = corridor_mask & (~endpoint_mask)

    penalized[apply_mask] = penalized[apply_mask] * penalty_factor + penalty_additive
    return cast(np.ndarray, penalized)


def generate_alternative_routes(
    grid: CostGrid,
    start: Tuple[int, int],
    goal: Tuple[int, int],
    config: Optional[RoutingConfig] = None,
    num_alternatives: int = 1,
    corridor_penalty_radius_px: Optional[int] = None,
    penalty_factor: float = 10.0,
    penalty_additive: float = 50.0
) -> Dict[str, Any]:
    """
    Compute a primary eco-route AND at least one genuinely distinct alternative
    least-cost route by penalizing cells within a corridor around the primary path.

    Args:
        grid: CostGrid instance
        start: (row, col) start pixel
        goal: (row, col) goal pixel
        config: Optional RoutingConfig
        num_alternatives: Number of distinct alternative routes to generate (>= 1)
        corridor_penalty_radius_px: Half-width (pixels) of penalized corridor around primary path
        penalty_factor: Multiplicative penalty inside primary corridor
        penalty_additive: Additive penalty inside primary corridor

    Returns:
        Dict with `primaryRoute` and `alternativeRoutes` (list)
    """
    if config is None:
        config = RoutingConfig()

    start_clamped = _clamp_edge_pixel(start[0], start[1], grid)
    goal_clamped = _clamp_edge_pixel(goal[0], goal[1], grid)

    primary_pixels, primary_cost = dijkstra_shortest_path(grid, start_clamped, goal_clamped, config)
    if not primary_pixels:
        raise ValueError("No primary path found")

    primary_coords = smooth_path(path_to_coordinates(primary_pixels, grid), grid=grid, config=config)
    primary_dist = _path_distance_km(primary_coords)

    if corridor_penalty_radius_px is None:
        corridor_penalty_radius_px = max(3, min(15, min(grid.height, grid.width) // 10))

    primary_set = set(primary_pixels)
    accumulated_paths = [primary_pixels]
    alternatives: List[Dict[str, Any]] = []

    for alt_idx in range(1, max(1, num_alternatives) + 1):
        rad = corridor_penalty_radius_px
        add_pen = penalty_additive
        alt_pixels: List[Tuple[int, int]] = []
        overlap_pct = 100.0

        # Up to 2 attempts if the first penalty wasn't wide/strong enough to separate paths
        base_eff_cost: Optional[np.ndarray] = None
        if grid.forest_data is not None:
            base_eff_cost, _ = _compute_cell_cost_grid(grid, config)

        for _ in range(2):
            if base_eff_cost is not None:
                penalized_eff = _penalize_path_corridor(
                    base_eff_cost, accumulated_paths, start_clamped, goal_clamped,
                    radius_px=rad, penalty_factor=penalty_factor, penalty_additive=add_pen
                )
                extra_penalty = np.maximum(0.0, penalized_eff - base_eff_cost).astype(np.float32)
                penalized_grid = CostGrid(
                    grid.data,
                    grid.transform,
                    grid.crs,
                    nodata=grid.nodata,
                    slope_data=grid.slope_data,
                    forest_data=grid.forest_data,
                    protected_data=grid.protected_data,
                    water_data=grid.water_data,
                    penalty_data=extra_penalty,
                )
            else:
                penalized_data = _penalize_path_corridor(
                    grid.data, accumulated_paths, start_clamped, goal_clamped,
                    radius_px=rad, penalty_factor=penalty_factor, penalty_additive=add_pen
                )
                penalized_grid = CostGrid(
                    penalized_data, grid.transform, grid.crs,
                    nodata=grid.nodata, slope_data=grid.slope_data
                )
            candidate_pixels, _ = dijkstra_shortest_path(
                penalized_grid, start_clamped, goal_clamped, config
            )
            if not candidate_pixels:
                break

            shared = len(set(candidate_pixels) & primary_set)
            cand_overlap = (shared / max(1, len(primary_set))) * 100.0
            alt_pixels = candidate_pixels
            overlap_pct = cand_overlap
            if cand_overlap < 60.0:
                break
            rad = int(math.ceil(rad * 1.5)) + 1
            add_pen *= 4.0

        if not alt_pixels:
            continue

        alt_coords = smooth_path(path_to_coordinates(alt_pixels, grid), grid=grid, config=config)
        alt_dist = _path_distance_km(alt_coords)
        alt_true_cost = _evaluate_pixel_path_cost(alt_pixels, grid, config)

        accumulated_paths.append(alt_pixels)
        alternatives.append({
            'alternativeIndex': alt_idx,
            'geometry': {
                'type': 'LineString',
                'coordinates': alt_coords
            },
            'distanceKm': round(alt_dist, 1),
            'totalCost': round(alt_true_cost, 2),
            'pathLength': len(alt_pixels),
            'corridorOverlapPct': round(overlap_pct, 1),
            'pixels': alt_pixels
        })

    return {
        'primaryRoute': {
            'geometry': {
                'type': 'LineString',
                'coordinates': primary_coords
            },
            'distanceKm': round(primary_dist, 1),
            'totalCost': round(primary_cost, 2),
            'pathLength': len(primary_pixels),
            'pixels': primary_pixels
        },
        'alternativeRoutes': alternatives
    }


def _resolve_pixel(pt: Sequence[float], grid: CostGrid) -> Tuple[int, int]:
    """Resolve either `[lon, lat]` world coordinates or `(row, col)` pixel indices."""
    if len(pt) < 2:
        raise ValueError(f"Expected 2-element coordinate/pixel, got {pt!r}")
    x_val, y_val = pt[0], pt[1]
    in_world_bounds = (
        (grid.x_min - grid.x_res) <= float(x_val) <= (grid.x_max + grid.x_res)
        and (grid.y_min - grid.y_res) <= float(y_val) <= (grid.y_max + grid.y_res)
    )
    if (
        isinstance(x_val, (int, np.integer))
        and isinstance(y_val, (int, np.integer))
        and not in_world_bounds
        and -1 <= int(x_val) <= grid.height
        and -1 <= int(y_val) <= grid.width
    ):
        return _clamp_edge_pixel(int(x_val), int(y_val), grid)
    return grid.world_to_pixel(float(x_val), float(y_val), clamp=True)


def _trace_path_cells(coords: List[List[float]], grid: CostGrid) -> List[Tuple[int, int]]:
    """Return ordered grid cells traversed by a polyline without consecutive duplicates."""
    if not coords:
        return []
    if len(coords) == 1:
        r0, c0 = grid.world_to_pixel(coords[0][0], coords[0][1], clamp=True)
        return [(r0, c0)]

    ordered: List[Tuple[int, int]] = []
    for i in range(len(coords) - 1):
        r0, c0 = grid.world_to_pixel(coords[i][0], coords[i][1], clamp=True)
        r1, c1 = grid.world_to_pixel(coords[i + 1][0], coords[i + 1][1], clamp=True)
        for cell in _supercover_line_cells(r0, c0, r1, c1):
            if not ordered or ordered[-1] != cell:
                ordered.append(cell)
    return ordered


def _corridor_cells_for_coords(
    coords: List[List[float]],
    grid: CostGrid,
    corridor_width_m: float
) -> Tuple[Set[Tuple[int, int]], float]:
    """Return unique valid grid cells inside the route corridor and area per cell (ha)."""
    if len(coords) < 2:
        return set(), 0.0

    path_cells = _trace_path_cells(coords, grid)
    half_width_px = (
        int(round((corridor_width_m / 2.0) / grid.cell_size_m))
        if corridor_width_m > grid.cell_size_m * 1.5
        else 0
    )

    if half_width_px > 0:
        r2 = half_width_px * half_width_px
        corridor_cells: Set[Tuple[int, int]] = set()
        for pr, pc in path_cells:
            for dr in range(-half_width_px, half_width_px + 1):
                for dc in range(-half_width_px, half_width_px + 1):
                    if dr * dr + dc * dc <= r2:
                        nr, nc = pr + dr, pc + dc
                        if grid.is_valid(nr, nc):
                            corridor_cells.add((nr, nc))
        return corridor_cells, grid.cell_area_ha

    scale_ratio = min(1.0, max(0.0, corridor_width_m) / grid.cell_size_m) if corridor_width_m > 0 else 1.0
    valid_cells = {cell for cell in path_cells if grid.is_valid(cell[0], cell[1])}
    return valid_cells, grid.cell_area_ha * scale_ratio


def extract_forest_segments(
    coords: List[List[float]],
    grid: CostGrid,
    corridor_width_m: Optional[float] = None,
    forest_threshold: float = DEFAULT_FOREST_COST_THRESHOLD
) -> Dict[str, Any]:
    """
    Extract contiguous route segments passing through forest cells as GeoJSON (`U7`).

    A cell is classified as forest when `grid.forest_data >= forest_threshold`
    (if multi-band component data is attached) or `grid.data >= 30.0` otherwise.

    Args:
        coords: Route coordinates as list of `[lon, lat]`
        grid: CostGrid instance
        corridor_width_m: Optional corridor width metadata (meters)
        forest_threshold: Excess forest cost threshold (default 29.0 for >=30% cover)

    Returns:
        GeoJSON FeatureCollection of `LineString` features for forest-crossing sub-segments
    """
    if len(coords) < 2:
        return {'type': 'FeatureCollection', 'features': []}

    raw_segments: List[List[List[float]]] = []
    current_run: List[List[float]] = []

    for i in range(len(coords) - 1):
        p0 = coords[i]
        p1 = coords[i + 1]
        r0, c0 = grid.world_to_pixel(p0[0], p0[1], clamp=True)
        r1, c1 = grid.world_to_pixel(p1[0], p1[1], clamp=True)
        steps = max(2, max(abs(r1 - r0), abs(c1 - c0)) * 2)

        start_k = 0 if i == 0 else 1
        for k in range(start_k, steps + 1):
            t = k / steps
            lon = float(p0[0]) + t * (float(p1[0]) - float(p0[0]))
            lat = float(p0[1]) + t * (float(p1[1]) - float(p0[1]))
            r, c = grid.world_to_pixel(lon, lat, clamp=True)
            in_forest = grid.is_forest_cell(r, c, forest_threshold=forest_threshold)

            if in_forest:
                pt = [round(lon, 6), round(lat, 6)]
                if not current_run or current_run[-1] != pt:
                    current_run.append(pt)
            else:
                if len(current_run) >= 2:
                    raw_segments.append(current_run)
                current_run = []

    if len(current_run) >= 2:
        raw_segments.append(current_run)

    features: List[Dict[str, Any]] = []
    for idx, seg in enumerate(raw_segments):
        simplified = smooth_path(seg, grid=None, max_angle_deg=1.0)
        if len(simplified) < 2:
            simplified = [seg[0], seg[-1]]
        props: Dict[str, Any] = {
            'segmentIndex': idx,
            'type': 'forest_crossing',
        }
        if corridor_width_m is not None:
            props['corridorWidthM'] = float(corridor_width_m)
        features.append({
            'type': 'Feature',
            'properties': props,
            'geometry': {
                'type': 'LineString',
                'coordinates': simplified,
            },
        })

    return {
        'type': 'FeatureCollection',
        'features': features,
    }


def compute_route_grid_breakdown(
    coords: List[List[float]],
    grid: CostGrid,
    config: Optional[RoutingConfig] = None,
    forest_threshold: float = DEFAULT_FOREST_COST_THRESHOLD
) -> Dict[str, Any]:
    """
    Compute local grid-based impact breakdown for a route (`P3`).

    Estimates forest area crossed (ha), protected area crossed (ha), distinct water
    crossings, mean terrain slope (degrees), slope penalty, and transparent `impactScore`
    with component weights (`impactComponents`).
    """
    if config is None:
        config = RoutingConfig()

    if len(coords) < 2:
        return {
            'forestCrossedHa': 0.0,
            'protectedCrossedHa': 0.0,
            'waterCrossings': 0,
            'meanSlopeDeg': 0.0,
            'slopePenalty': 0.0,
            'impactScore': 0.0,
            'impactComponents': {
                'forestHa': 0.0,
                'protectedHa': 0.0,
                'waterCrossings': 0,
                'meanSlopeDeg': 0.0,
                'slopePenalty': 0.0,
                'distanceKm': 0.0,
                'weights': {'forest': 1.0, 'protected': 2.0, 'waterCrossing': 5.0, 'slope': 1.0},
                'formula': '(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm',
            },
        }

    path_cells = _trace_path_cells(coords, grid)
    corridor_cells, area_per_cell_ha = _corridor_cells_for_coords(coords, grid, config.corridor_width_m)

    forest_cells_count = sum(
        1 for (r, c) in corridor_cells if grid.is_forest_cell(r, c, forest_threshold=forest_threshold)
    )
    forest_ha = forest_cells_count * area_per_cell_ha

    protected_cells_count = 0
    if grid.protected_data is not None:
        protected_cells_count = sum(1 for (r, c) in corridor_cells if grid.get_protected(r, c) > 0.0)
    protected_ha = protected_cells_count * area_per_cell_ha

    water_crossings = 0
    if grid.water_data is not None:
        in_water = False
        for r, c in path_cells:
            cell_wet = grid.get_water(r, c) > 0.0
            if cell_wet and not in_water:
                water_crossings += 1
            in_water = cell_wet

    mean_slope_deg = 0.0
    if grid.slope_data is not None and path_cells:
        slopes = [max(0.0, grid.get_slope(r, c)) for (r, c) in path_cells]
        mean_slope_deg = sum(slopes) / len(slopes)

    slope_penalty = max(0.0, config.slope_weight) * (mean_slope_deg / 45.0) * 10.0
    dist_km = _path_distance_km(coords)
    raw_impact = forest_ha + 2.0 * protected_ha + 5.0 * water_crossings + slope_penalty
    impact_score = raw_impact / max(0.1, dist_km)

    return {
        'forestCrossedHa': round(forest_ha, 2),
        'protectedCrossedHa': round(protected_ha, 2),
        'waterCrossings': int(water_crossings),
        'meanSlopeDeg': round(mean_slope_deg, 2),
        'slopePenalty': round(slope_penalty, 3),
        'impactScore': round(impact_score, 3),
        'impactComponents': {
            'forestHa': round(forest_ha, 2),
            'protectedHa': round(protected_ha, 2),
            'waterCrossings': int(water_crossings),
            'meanSlopeDeg': round(mean_slope_deg, 2),
            'slopePenalty': round(slope_penalty, 3),
            'distanceKm': round(dist_km, 2),
            'weights': {
                'forest': 1.0,
                'protected': 2.0,
                'waterCrossing': 5.0,
                'slope': 1.0,
            },
            'formula': '(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm',
        },
    }


def compute_tradeoff_sweep(
    grid: CostGrid,
    start_pt: Sequence[float],
    end_pt: Sequence[float],
    base_config: RoutingConfig,
    weights: Optional[List[float]] = None,
    forest_threshold: float = DEFAULT_FOREST_COST_THRESHOLD
) -> List[Dict[str, Any]]:
    """
    Run a `forest_weight` sweep on a single `CostGrid` (`T1`, zero GEE calls).

    Args:
        grid: Pre-fetched CostGrid
        start_pt: `[lon, lat]` start coordinate (or `(row, col)` pixel)
        end_pt: `[lon, lat]` end coordinate (or `(row, col)` pixel)
        base_config: Base RoutingConfig (gradient, corridor width, weights)
        weights: Optional list of forest weights (defaults to `[0, 0.5, 1, 2, 3, 5, 7, 10, 15, 20]`)
        forest_threshold: Excess forest threshold for local forest area calculation

    Returns:
        List of `{weight, distance_km, forest_ha, path_coords}` dicts
    """
    sweep_weights = list(DEFAULT_TRADEOFF_WEIGHTS) if weights is None else [float(w) for w in weights]
    start_px = _resolve_pixel(start_pt, grid)
    end_px = _resolve_pixel(end_pt, grid)

    results: List[Dict[str, Any]] = []
    for w in sweep_weights:
        cfg = replace(
            base_config,
            forest_weight=float(w),
            ignore_ecology=(float(w) == 0.0),
        )
        pixels, _ = dijkstra_shortest_path(grid, start_px, end_px, cfg)
        if not pixels:
            continue
        coords = smooth_path(path_to_coordinates(pixels, grid), grid=grid, config=cfg)
        dist_km = _path_distance_km(coords)

        corridor_cells, area_per_cell_ha = _corridor_cells_for_coords(coords, grid, cfg.corridor_width_m)
        forest_ha = sum(
            1 for (r, c) in corridor_cells if grid.is_forest_cell(r, c, forest_threshold=forest_threshold)
        ) * area_per_cell_ha

        results.append({
            'weight': float(w),
            'distance_km': round(dist_km, 2),
            'forest_ha': round(forest_ha, 2),
            'path_coords': coords,
        })

    return results


def find_knee_weight(sweep_points: List[Dict[str, Any]]) -> float:
    """
    Find the Pareto knee weight using normalized perpendicular distance (`T3`).

    Normalizes `(distance_km, forest_ha)` to `[0, 1] x [0, 1]` and maximizes signed
    perpendicular distance toward `(0, 0)` from the chord connecting `(min_dist, max_forest)`
    to `(max_dist, min_forest)`. Falls back gracefully when routes are identical or collinear.
    """
    default_balanced = float(ROUTE_PRESETS['balanced']['forest_weight'])
    if not sweep_points:
        return default_balanced
    if len(sweep_points) == 1:
        return float(sweep_points[0]['weight'])

    dists = [float(p['distance_km']) for p in sweep_points]
    forests = [float(p['forest_ha']) for p in sweep_points]
    min_d, max_d = min(dists), max(dists)
    min_f, max_f = min(forests), max(forests)
    span_d = max_d - min_d
    span_f = max_f - min_f

    if span_d < 1e-9 and span_f < 1e-9:
        return default_balanced
    if span_f < 1e-9:
        # No forest reduction along sweep; pick default balanced or lightest weight
        return default_balanced
    if span_d < 1e-9:
        # Free forest reduction with zero extra distance; pick lightest weight achieving min forest
        for pt in sweep_points:
            if abs(float(pt['forest_ha']) - min_f) < 1e-9:
                return float(pt['weight'])

    best_score = -float('inf')
    best_weight: Optional[float] = None
    sqrt2 = math.sqrt(2.0)

    for pt in sweep_points:
        x = (float(pt['distance_km']) - min_d) / span_d
        y = (float(pt['forest_ha']) - min_f) / span_f
        # Signed distance toward (0, 0) from chord (0, 1) -> (1, 0): x + y - 1 = 0
        signed_dist = (1.0 - (x + y)) / sqrt2
        if signed_dist > best_score + 1e-9:
            best_score = signed_dist
            best_weight = float(pt['weight'])

    if best_weight is None or best_score <= 1e-9:
        # Linear / non-convex front fallback: pick interior point closest to mid-range
        return float(sweep_points[len(sweep_points) // 2]['weight'])

    return best_weight


def compute_preset_routes(
    grid: CostGrid,
    start_pt: Sequence[float],
    end_pt: Sequence[float],
    infrastructure_type: str = 'road',
    auto_knee: bool = True,
    sweep_weights: Optional[List[float]] = None,
    include_alternatives: bool = False,
    include_forest_segments: bool = True,
    forest_threshold: float = DEFAULT_FOREST_COST_THRESHOLD
) -> Dict[str, Any]:
    """
    Compute Fastest, Balanced, and Greenest preset routes on a single `CostGrid` (`W2`/`T3`).

    Executes zero additional GEE calls. When `auto_knee=True`, runs `compute_tradeoff_sweep`
    and uses `find_knee_weight` to dynamically tune the `balanced` preset weight.

    Returns:
        Dict with `fastest`, `balanced`, `greenest`, `kneeWeight`, `tradeoffSweep`,
        `infrastructureType`, and `presetMetadata`.
    """
    start_px = _resolve_pixel(start_pt, grid)
    end_px = _resolve_pixel(end_pt, grid)
    res_m = max(1, int(round(grid.cell_size_m)))
    base_cfg = get_routing_config(infrastructure_type=infrastructure_type, resolution_m=res_m)

    tradeoff_sweep: List[Dict[str, Any]] = []
    if auto_knee:
        tradeoff_sweep = compute_tradeoff_sweep(
            grid,
            start_pt,
            end_pt,
            base_cfg,
            weights=sweep_weights,
            forest_threshold=forest_threshold,
        )
        balanced_weight = find_knee_weight(tradeoff_sweep)
    else:
        balanced_weight = float(ROUTE_PRESETS['balanced']['forest_weight'])

    preset_configs: Dict[str, RoutingConfig] = {
        'fastest': get_routing_config(infrastructure_type, preset='fastest', resolution_m=res_m),
        'balanced': get_routing_config(
            infrastructure_type,
            preset='balanced',
            forest_weight=balanced_weight,
            resolution_m=res_m,
        ),
        'greenest': get_routing_config(infrastructure_type, preset='greenest', resolution_m=res_m),
    }

    routes_out: Dict[str, Dict[str, Any]] = {}
    for preset_name, cfg in preset_configs.items():
        pixels, total_cost = dijkstra_shortest_path(grid, start_px, end_px, cfg)
        if not pixels:
            raise ValueError(f"No path found for preset '{preset_name}'")

        coords = smooth_path(path_to_coordinates(pixels, grid), grid=grid, config=cfg)
        dist_km = _path_distance_km(coords)
        breakdown = compute_route_grid_breakdown(
            coords, grid, cfg, forest_threshold=forest_threshold
        )

        entry: Dict[str, Any] = {
            'preset': preset_name,
            'label': ROUTE_PRESETS[preset_name]['label'],
            'geometry': {
                'type': 'LineString',
                'coordinates': coords,
            },
            'distanceKm': round(dist_km, 2),
            'totalCost': round(total_cost, 2),
            'pathLength': len(pixels),
            'forestWeight': cfg.forest_weight,
            'ignoreEcology': cfg.ignore_ecology,
            **breakdown,
        }

        if include_forest_segments:
            entry['forestSegments'] = extract_forest_segments(
                coords,
                grid,
                corridor_width_m=cfg.corridor_width_m,
                forest_threshold=forest_threshold,
            )

        if include_alternatives:
            alt_res = generate_alternative_routes(grid, start_px, end_px, config=cfg, num_alternatives=1)
            entry['alternativeRoutes'] = [
                {k: v for k, v in alt.items() if k != 'pixels'}
                for alt in alt_res['alternativeRoutes']
            ]

        routes_out[preset_name] = entry

    fastest_dist = float(routes_out['fastest']['distanceKm'])
    fastest_forest = float(routes_out['fastest']['forestCrossedHa'])

    for preset_name in ('fastest', 'balanced', 'greenest'):
        r_obj = routes_out[preset_name]
        d_km = float(r_obj['distanceKm'])
        f_ha = float(r_obj['forestCrossedHa'])
        extra_km = d_km - fastest_dist
        extra_pct = (extra_km / fastest_dist * 100.0) if fastest_dist > 0 else 0.0
        saved_ha = fastest_forest - f_ha
        red_pct = (saved_ha / fastest_forest * 100.0) if fastest_forest > 0 else 0.0

        r_obj['extraKmVsFastest'] = round(extra_km, 2)
        r_obj['extraPctVsFastest'] = round(extra_pct, 1)
        r_obj['forestSavedHaVsFastest'] = round(saved_ha, 2)
        r_obj['forestReductionPctVsFastest'] = round(red_pct, 1)

    return {
        'fastest': routes_out['fastest'],
        'balanced': routes_out['balanced'],
        'greenest': routes_out['greenest'],
        'kneeWeight': balanced_weight,
        'tradeoffSweep': [
            {k: v for k, v in pt.items() if k != 'path_coords'}
            for pt in tradeoff_sweep
        ],
        'infrastructureType': infrastructure_type,
        'presetMetadata': {
            k: {
                'label': v['label'],
                'forestWeight': balanced_weight if k == 'balanced' else v['forest_weight'],
                'ignoreEcology': v['ignore_ecology'],
            }
            for k, v in ROUTE_PRESETS.items()
        },
    }


# Default tree cover threshold for forest definition (consistent with cost surface)
TREE_COVER_THRESHOLD = 30
# Corridor width for forest crossing calculation (meters) - wider to ensure pixel coverage at 30m scale
FOREST_CORRIDOR_WIDTH_M = 2000


def compute_route_gee_hansen(
    start: List[float],
    end: List[float],
    corridor_width_m: float = 1000,
    year: int = 2024,
    tree_cover_threshold: int = TREE_COVER_THRESHOLD,
    infrastructure_type: str = "road"
) -> Dict[str, Any]:
    """
    Compute route using GEE detour method with Hansen GFC cost surface (>= 100 km fallback).

    Runs in: GEE

    Args:
        start: [lon, lat] start point
        end: [lon, lat] end point
        corridor_width_m: Corridor width parameter
        year: Year for forest cover
        tree_cover_threshold: Tree cover threshold for forest definition
        infrastructure_type: "road", "rail", or "railway"

    Returns:
        Route comparison dict with ecoRoute, directRoute, comparison
    """
    from metrics_hansen import get_forest_mask_year, compute_forest_crossed_by_line_hansen
    from route import create_detour_route, compute_direct_route

    forest = get_forest_mask_year(year, tree_cover_threshold=tree_cover_threshold)
    forest_cost = forest.multiply(9).add(1).rename('forest_cost')

    infra = (infrastructure_type or "road").lower()
    if infra in ("rail", "railway"):
        dem = ee.Image(SRTM_DEM)
        slope = ee.Terrain.slope(dem).rename('slope')
        slope_cost = slope.divide(45).min(1).multiply(15).add(1).rename('slope_cost')
        cost_surface = forest_cost.add(slope_cost.multiply(0.5)).rename('cost')
    else:
        cost_surface = forest_cost.rename('cost')

    direct = compute_direct_route(start, end)
    eco = create_detour_route(start, end, cost_surface)

    direct_forest_ha = compute_forest_crossed_by_line_hansen(
        direct['geometry']['coordinates'],
        FOREST_CORRIDOR_WIDTH_M,
        year,
        tree_cover_threshold
    )

    eco_forest_ha = compute_forest_crossed_by_line_hansen(
        eco['geometry']['coordinates'],
        FOREST_CORRIDOR_WIDTH_M,
        year,
        tree_cover_threshold
    )

    direct_impact = direct_forest_ha / direct['distanceKm'] if direct['distanceKm'] > 0 else 0.0
    eco_impact = eco_forest_ha / eco['distanceKm'] if eco['distanceKm'] > 0 else 0.0
    savings_percent = ((direct_forest_ha - eco_forest_ha) / direct_forest_ha * 100.0) if direct_forest_ha > 0 else 0.0

    return {
        'ecoRoute': {
            'geometry': eco['geometry'],
            'distanceKm': eco['distanceKm'],
            'forestCrossedHa': round(eco_forest_ha, 2),
            'impactScore': round(eco_impact, 3)
        },
        'directRoute': {
            'geometry': direct['geometry'],
            'distanceKm': direct['distanceKm'],
            'forestCrossedHa': round(direct_forest_ha, 2),
            'impactScore': round(direct_impact, 3)
        },
        'comparison': {
            'eco': {
                'distanceKm': eco['distanceKm'],
                'forestCrossedHa': round(eco_forest_ha, 2),
                'impactScore': round(eco_impact, 3)
            },
            'direct': {
                'distanceKm': direct['distanceKm'],
                'forestCrossedHa': round(direct_forest_ha, 2),
                'impactScore': round(direct_impact, 3)
            },
            'savings': {
                'forestHa': round(direct_forest_ha - eco_forest_ha, 2),
                'percentReduction': round(savings_percent, 1)
            }
        },
        'method': 'gee_detour_hansen'
    }


def compute_route_local(
    cost_grid_data: Dict[str, Any],
    config: Optional[RoutingConfig] = None,
    include_alternatives: bool = True
) -> Dict[str, Any]:
    """
    Main entry point for local least-cost path routing (and alternative route generation).

    Uses GEE's `sampleRectangle` (capped at 262,144 pixels) to pull the bounded
    corridor grid, then runs local A*/Dijkstra with engineering constraints.
    Preserves `method='local_dijkstra_fallback'` on any error (never masks errors).

    Args:
        cost_grid_data: Dict from `metrics_hansen.export_cost_grid_for_routing`
        config: Optional RoutingConfig
        include_alternatives: Also compute corridor-penalized alternative route(s)

    Returns:
        Dict with geometry, distanceKm, method, totalCost, pathLength, and alternativeRoutes
    """
    if config is None:
        config = RoutingConfig()

    start = cost_grid_data['start']
    end = cost_grid_data['end']
    cost_image = cost_grid_data['cost_image']
    corridor_geometry = cost_grid_data['corridor_geometry']

    try:
        cost_grid = create_cost_grid_from_gee(
            cost_image,
            corridor_geometry,
            scale=cost_grid_data['scale'],
            bounds=cost_grid_data.get('bounds'),
            crs=cost_grid_data.get('crs', 'EPSG:4326')
        )

        start_row, start_col = cost_grid.world_to_pixel(start[0], start[1], clamp=True)
        end_row, end_col = cost_grid.world_to_pixel(end[0], end[1], clamp=True)

        if include_alternatives:
            routes = generate_alternative_routes(
                cost_grid, (start_row, start_col), (end_row, end_col), config=config
            )
            primary = routes['primaryRoute']
            alts = [
                {k: v for k, v in alt.items() if k != 'pixels'}
                for alt in routes['alternativeRoutes']
            ]
            return {
                'geometry': primary['geometry'],
                'distanceKm': primary['distanceKm'],
                'method': 'local_dijkstra',
                'totalCost': primary['totalCost'],
                'pathLength': primary['pathLength'],
                'alternativeRoutes': alts
            }

        path_pixels, total_cost = dijkstra_shortest_path(
            cost_grid, (start_row, start_col), (end_row, end_col), config
        )
        if not path_pixels:
            raise ValueError("No path found")

        path_coords = smooth_path(
            path_to_coordinates(path_pixels, cost_grid),
            grid=cost_grid,
            config=config
        )
        total_distance = _path_distance_km(path_coords)

        return {
            'geometry': {
                'type': 'LineString',
                'coordinates': path_coords
            },
            'distanceKm': round(total_distance, 1),
            'method': 'local_dijkstra',
            'totalCost': round(total_cost, 2),
            'pathLength': len(path_pixels)
        }

    except Exception as e:
        direct_distance = haversine_distance(start[1], start[0], end[1], end[0])
        return {
            'geometry': {
                'type': 'LineString',
                'coordinates': [start, end]
            },
            'distanceKm': round(direct_distance, 1),
            'method': 'local_dijkstra_fallback',
            'fallback_reason': str(e)
        }


if __name__ == '__main__':
    # 1. Uniform 100x100 grid A* test
    uniform_grid = CostGrid(
        data=np.ones((100, 100), dtype=np.float32),
        transform=[0.001, 0, 77.0, 0, -0.001, 28.0]
    )
    cfg = RoutingConfig(resolution_m=100, corridor_width_m=100.0)
    path_u, cost_u = dijkstra_shortest_path(uniform_grid, (50, 10), (50, 90), cfg)
    assert len(path_u) == 81 and abs(cost_u - 80.0) < 1e-3, (len(path_u), cost_u)
    print(f"[PASS] Uniform grid A*: path_len={len(path_u)}, cost={cost_u:.2f}")

    # 2. Forest barrier avoidance + cost-aware smoothing + alternative route test
    barrier_data = np.ones((60, 60), dtype=np.float32)
    barrier_data[20:40, 25:35] = 100.0  # Forest block in center
    slope_arr = np.zeros((60, 60), dtype=np.float32)
    slope_arr[10:20, 25:35] = 25.0  # Steep ridge north of forest (blocks rail max_gradient_deg=2.0)

    barrier_grid = CostGrid(
        data=barrier_data,
        transform=[0.001, 0, 77.0, 0, -0.001, 28.0],
        slope_data=slope_arr
    )
    rail_cfg = RoutingConfig(
        resolution_m=100, max_gradient_deg=2.0, enforce_max_gradient=True, corridor_width_m=100.0
    )
    routes = generate_alternative_routes(barrier_grid, (30, 5), (30, 55), config=rail_cfg, num_alternatives=1)
    primary = routes['primaryRoute']
    alt = routes['alternativeRoutes'][0]

    # Verify primary smoothed path never cuts through forest (cost=100) or steep ridge (slope=25)
    p_coords = primary['geometry']['coordinates']
    for i in range(len(p_coords) - 1):
        assert _line_of_sight_safe(p_coords[i], p_coords[i + 1], barrier_grid, 5.0, rail_cfg), (
            "Smoothed path violated forest or gradient constraint!"
        )
    assert alt['corridorOverlapPct'] < 60.0, f"Alternative overlap too high: {alt['corridorOverlapPct']}"
    print(
        f"[PASS] Forest+slope avoidance & smoothing: primary_pts={len(p_coords)}, "
        f"primary_cost={primary['totalCost']}, alt_cost={alt['totalCost']}, "
        f"overlap={alt['corridorOverlapPct']}%"
    )

    # 3. Boundary clamping test (edge coordinates on max_lon / min_lat)
    r_edge, c_edge = barrier_grid.world_to_pixel(barrier_grid.x_max, barrier_grid.y_min, clamp=True)
    assert barrier_grid.is_valid(r_edge, c_edge), (r_edge, c_edge)
    edge_path, _ = dijkstra_shortest_path(barrier_grid, (0, 0), (barrier_grid.height, barrier_grid.width), cfg)
    assert len(edge_path) > 0
    print(f"[PASS] Boundary clamping: edge=({r_edge}, {c_edge}), path_len={len(edge_path)}")

