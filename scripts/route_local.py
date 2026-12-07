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
from dataclasses import dataclass
from typing import List, Dict, Any, Tuple, Optional

from metrics_hansen import SRTM_DEM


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

    # Algorithm
    use_astar: bool = True  # A* with admissible heuristic vs pure Dijkstra
    diagonal_movement: bool = True  # 8-connected vs 4-connected

    # Engineering constraints
    enforce_max_gradient: bool = True
    enforce_curve_radius: bool = False  # Reserved for future curvature checks


class CostGrid:
    """Wrapper for 2D cost (and optional slope) grid arrays with geospatial metadata."""

    def __init__(
        self,
        data: np.ndarray,
        transform: List[float],
        crs: str = 'EPSG:4326',
        nodata: float = 0.0,
        slope_data: Optional[np.ndarray] = None
    ):
        """
        Args:
            data: 2D numpy array of traversal costs (>= 1.0 for valid pixels)
            transform: Affine transform [x_res, 0, x_min, 0, -y_res, y_max]
            crs: Coordinate reference system
            nodata: No-data value
            slope_data: Optional 2D numpy array of terrain slope in degrees
        """
        self.data = data.astype(np.float32)
        self.transform = transform
        self.crs = crs
        self.nodata = nodata
        self.height, self.width = self.data.shape
        self.slope_data = slope_data.astype(np.float32) if slope_data is not None else None

        # Extract resolution and bounds
        self.x_res = abs(transform[0])
        self.y_res = abs(transform[4])
        self.x_min = transform[2]
        self.y_max = transform[5]
        self.x_max = self.x_min + self.width * self.x_res
        self.y_min = self.y_max - self.height * self.y_res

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

    def get_slope(self, row: int, col: int) -> float:
        """Get terrain slope in degrees at pixel (0.0 if slope_data not attached)."""
        if self.slope_data is None:
            return 0.0
        if 0 <= row < self.height and 0 <= col < self.width:
            val = float(self.slope_data[row, col])
            return 0.0 if np.isnan(val) else val
        return float('inf')


def create_cost_grid_from_gee(
    cost_image: 'ee.Image',
    geometry: 'ee.Geometry',
    scale: int = 30,
    max_pixels: int = 262144,
    bounds: Optional[List[float]] = None,
    crs: str = 'EPSG:4326'
) -> CostGrid:
    """
    Extract cost (and optional slope) grid from GEE image in a single `sampleRectangle` call.

    Args:
        cost_image: ee.Image with `'cost'` band (and optional `'slope'` band)
        geometry: Region to extract
        scale: Resolution in meters
        max_pixels: Maximum pixels allowed by sampleRectangle (262144)
        bounds: Optional precomputed [min_lon, min_lat, max_lon, max_lat] to avoid extra `.getInfo()`
        crs: Output CRS string (default 'EPSG:4326')

    Returns:
        CostGrid object with numpy cost array (and slope_data if present)
    """
    cost_image = cost_image.toFloat()

    if bounds is not None and len(bounds) == 4:
        min_lon, min_lat, max_lon, max_lat = [float(v) for v in bounds]
    else:
        geom_bounds = geometry.bounds().getInfo()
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

    # Single sampleRectangle call retrieves all bands ('cost' and optional 'slope')
    sampled = cost_image.sampleRectangle(
        region=geometry,
        defaultValue=1
    ).getInfo()

    props = sampled.get('properties', {})
    cost_array = props.get('cost', [])
    if not cost_array:
        raise ValueError("No cost data returned from GEE")

    data = np.array(cost_array, dtype=np.float32)
    actual_h, actual_w = data.shape

    slope_data = None
    slope_array = props.get('slope')
    if slope_array is not None:
        slope_candidate = np.array(slope_array, dtype=np.float32)
        if slope_candidate.shape == data.shape:
            slope_data = slope_candidate

    # Compute exact affine transform from actual array shape and region bounds
    x_res = width_deg / actual_w
    y_res = height_deg / actual_h
    transform = [x_res, 0.0, min_lon, 0.0, -y_res, max_lat]

    return CostGrid(data, transform, crs, nodata=0.0, slope_data=slope_data)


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
    - `config.forest_weight` on excess cost above baseline (1.0) and `config.slope_weight`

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

    radius_px = 0
    if config.corridor_width_m > config.resolution_m and config.resolution_m > 0:
        radius_px = min(2, int(round((config.corridor_width_m / 2.0) / config.resolution_m)))

    enforce_slope = config.enforce_max_gradient and (grid.slope_data is not None)

    for dr, dc, move_cost in directions:
        nr, nc = row + dr, col + dc
        if not grid.is_valid(nr, nc):
            continue

        slope_deg = 0.0
        if grid.slope_data is not None:
            slope_deg = grid.get_slope(nr, nc)
            if enforce_slope and slope_deg > config.max_gradient_deg:
                continue

        raw_cost = _corridor_footprint_cost(nr, nc, grid, radius_px)
        # Keep baseline cost >= 1.0 so A* heuristic remains admissible
        weighted_cost = 1.0 + max(0.0, raw_cost - 1.0) * config.forest_weight
        if grid.slope_data is not None and config.slope_weight > 0:
            weighted_cost += config.slope_weight * (max(0.0, slope_deg) / 45.0) * 10.0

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
    Find shortest path using Dijkstra or A*.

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

    start = (start_row, start_col)
    goal = (goal_row, goal_col)

    open_set: List[Tuple[float, float, int, int]] = []
    g_score: Dict[Tuple[int, int], float] = {start: 0.0}
    came_from: Dict[Tuple[int, int], Tuple[int, int]] = {}

    initial_h = heuristic(start_row, start_col, goal_row, goal_col, grid) if config.use_astar else 0.0
    heapq.heappush(open_set, (initial_h, 0.0, start_row, start_col))

    visited = set()

    while open_set:
        _, g, row, col = heapq.heappop(open_set)

        if (row, col) in visited:
            continue
        visited.add((row, col))

        if (row, col) == goal:
            path = []
            current = goal
            while current in came_from:
                path.append(current)
                current = came_from[current]
            path.append(start)
            path.reverse()
            return path, g

        for nr, nc, move_cost in get_neighbors(row, col, grid, config):
            if (nr, nc) in visited:
                continue

            tentative_g = g + move_cost

            if (nr, nc) not in g_score or tentative_g < g_score[(nr, nc)]:
                came_from[(nr, nc)] = (row, col)
                g_score[(nr, nc)] = tentative_g
                h = heuristic(nr, nc, goal_row, goal_col, grid) if config.use_astar else 0.0
                heapq.heappush(open_set, (tentative_g + h, tentative_g, nr, nc))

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
    config: Optional[RoutingConfig]
) -> bool:
    """Verify every cell along segment p1->p2 is valid, under gradient cap, and under cost threshold."""
    r0, c0 = grid.world_to_pixel(p1[0], p1[1], clamp=True)
    r1, c1 = grid.world_to_pixel(p2[0], p2[1], clamp=True)
    enforce_slope = config is not None and config.enforce_max_gradient and grid.slope_data is not None

    for r, c in _supercover_line_cells(r0, c0, r1, c1):
        if not grid.is_valid(r, c):
            return False
        if grid.get_cost(r, c) > max_allowed_cost:
            return False
        if enforce_slope and grid.get_slope(r, c) > config.max_gradient_deg:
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
        config: Optional RoutingConfig (for `max_gradient_deg` check during smoothing)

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
    # First compute per-vertex cell cost so each sub-path sets its local ceiling
    vertex_costs = []
    for pt in coords:
        r, c = grid.world_to_pixel(pt[0], pt[1], clamp=True)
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
            if _line_of_sight_safe(coords[i], coords[j], grid, allowed_cost, config):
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
    total = 0.0
    for i in range(len(path) - 1):
        r0, c0 = path[i]
        r1, c1 = path[i + 1]
        step_dist = math.hypot(r1 - r0, c1 - c0)
        raw_cost = grid.get_cost(r1, c1)
        weighted = 1.0 + max(0.0, raw_cost - 1.0) * config.forest_weight
        if grid.slope_data is not None and config.slope_weight > 0:
            weighted += config.slope_weight * (max(0.0, grid.get_slope(r1, c1)) / 45.0) * 10.0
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
    return penalized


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
        for _ in range(2):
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
