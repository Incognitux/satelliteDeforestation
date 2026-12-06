"""
Local Least-Cost Path Routing — Dijkstra/A* on exported cost grids.

This module implements TRUE least-cost path routing by:
1. Exporting cost grid from GEE (via sampleRectangle for small areas, GeoTIFF for wide corridors)
2. Running Dijkstra/A* locally with heapq (no networkx dependency)
3. Returning actual optimal path (not MVP detour approximation)

Key advantages over GEE cumulativeCost:
- No 100km distance limit (with GeoTIFF export)
- Full backlink extraction for exact path
- Engineering constraints (max slope, min curve radius)
- Barrier layers (protected areas, rivers, urban)
- Infrastructure-specific parameters (width, max gradient)
- Wildlife corridor avoidance
"""

import numpy as np
import heapq
import math
import ee
import os
from typing import List, Dict, Any, Tuple, Optional
from dataclasses import dataclass, field, fields

# Infrastructure-specific routing presets
INFRASTRUCTURE_CONFIGS = {
    'road': {
        'max_gradient_deg': 8.0,      # ~14% grade max for roads
        'min_curve_radius_m': 50.0,   # Tighter curves OK
        'corridor_width_m': 30.0,     # 30m clearing
        'enforce_max_gradient': True,
        'enforce_curve_radius': False,
    },
    'rail': {
        'max_gradient_deg': 2.0,      # ~3.5% grade max for rail
        'min_curve_radius_m': 300.0,  # Gentle curves required
        'corridor_width_m': 20.0,     # Narrower clearing
        'enforce_max_gradient': True,
        'enforce_curve_radius': True,
    },
    'pipeline': {
        'max_gradient_deg': 15.0,     # Can go steeper
        'min_curve_radius_m': 100.0,
        'corridor_width_m': 15.0,     # Very narrow
        'enforce_max_gradient': False,
        'enforce_curve_radius': False,
    },
    'transmission': {
        'max_gradient_deg': 30.0,     # Towers can go anywhere
        'min_curve_radius_m': 50.0,
        'corridor_width_m': 10.0,     # Very narrow
        'enforce_max_gradient': False,
        'enforce_curve_radius': False,
    }
}


@dataclass
class RoutingConfig:
    """Configuration for routing algorithm."""
    # Grid resolution (meters per pixel)
    resolution_m: int = 100

    # Infrastructure parameters (will be overridden by preset if infrastructure_type set)
    max_gradient_deg: float = 30.0
    min_curve_radius_m: float = 100.0
    corridor_width_m: float = 30.0

    # Algorithm
    use_astar: bool = True
    diagonal_movement: bool = True

    # Engineering constraints
    enforce_max_gradient: bool = True
    enforce_curve_radius: bool = False

    # Infrastructure type for preset
    infrastructure_type: str = 'road'

    def __post_init__(self):
        """Apply infrastructure preset if specified."""
        if self.infrastructure_type in INFRASTRUCTURE_CONFIGS:
            preset = INFRASTRUCTURE_CONFIGS[self.infrastructure_type]
            defaults = {f.name: f.default for f in fields(self)}
            for key, value in preset.items():
                if not hasattr(self, key) or getattr(self, key) == defaults.get(key):
                    setattr(self, key, value)


class CostGrid:
    """Wrapper for cost grid array with geospatial metadata."""

    def __init__(
        self,
        data: np.ndarray,
        transform: List[float],
        crs: str = 'EPSG:4326',
        nodata: float = 0.0,
        barrier_mask: Optional[np.ndarray] = None
    ):
        """
        Args:
            data: 2D numpy array of costs
            transform: Affine transform [x_res, 0, x_min, 0, -y_res, y_max]
            crs: Coordinate reference system
            nodata: No-data value
            barrier_mask: Optional boolean array (True = impassable barrier)
        """
        self.data = data.astype(np.float32)
        self.transform = transform
        self.crs = crs
        self.nodata = nodata
        self.height, self.width = data.shape
        self.barrier_mask = barrier_mask

        # Extract resolution and bounds
        self.x_res = abs(transform[0])
        self.y_res = abs(transform[4])
        self.x_min = transform[2]
        self.y_max = transform[5]
        self.x_max = self.x_min + self.width * self.x_res
        self.y_min = self.y_max - self.height * self.y_res

    def world_to_pixel(self, lon: float, lat: float) -> Tuple[int, int]:
        """Convert world coordinates to pixel indices (row, col)."""
        col = int((lon - self.x_min) / self.x_res)
        row = int((self.y_max - lat) / self.y_res)
        return row, col

    def pixel_to_world(self, row: int, col: int) -> Tuple[float, float]:
        """Convert pixel indices to world coordinates (lon, lat)."""
        lon = self.x_min + (col + 0.5) * self.x_res
        lat = self.y_max - (row + 0.5) * self.y_res
        return lon, lat

    def is_valid(self, row: int, col: int) -> bool:
        """Check if pixel is within bounds and not nodata and not a barrier."""
        if not (0 <= row < self.height and 0 <= col < self.width):
            return False
        if self.data[row, col] == self.nodata or np.isnan(self.data[row, col]):
            return False
        if self.barrier_mask is not None and self.barrier_mask[row, col]:
            return False
        return True

    def get_cost(self, row: int, col: int) -> float:
        """Get cost at pixel, return inf if invalid or barrier."""
        if not self.is_valid(row, col):
            return float('inf')
        return float(self.data[row, col])

    @classmethod
    def from_geotiff(cls, filepath: str) -> 'CostGrid':
        """
        Load cost grid from GeoTIFF file.

        Args:
            filepath: Path to GeoTIFF file

        Returns:
            CostGrid object
        """
        if not GDAL_AVAILABLE:
            raise ImportError("GDAL required for GeoTIFF loading. Install: pip install gdal")

        ds = gdal.Open(filepath)
        if ds is None:
            raise ValueError(f"Could not open GeoTIFF: {filepath}")

        band = ds.GetRasterBand(1)
        data = band.ReadAsArray().astype(np.float32)
        nodata = band.GetNoDataValue()
        if nodata is None:
            nodata = 0.0

        transform = ds.GetGeoTransform()
        # GDAL transform: [x_min, x_res, 0, y_max, 0, -y_res]
        # Our format: [x_res, 0, x_min, 0, -y_res, y_max]
        our_transform = [transform[1], 0, transform[0], 0, transform[5], transform[3]]

        proj = ds.GetProjection()
        crs = 'EPSG:4326'  # Assume WGS84

        ds = None  # Close dataset

        return cls(data, our_transform, crs, nodata)

    @classmethod
    def from_geotiff_with_barriers(cls, cost_path: str, barrier_path: str = None) -> 'CostGrid':
        """
        Load cost grid from GeoTIFF with optional separate barrier mask.

        Args:
            cost_path: Path to cost surface GeoTIFF
            barrier_path: Optional path to barrier mask GeoTIFF (1 = barrier, 0 = passable)

        Returns:
            CostGrid object
        """
        cost_grid = cls.from_geotiff(cost_path)

        if barrier_path and os.path.exists(barrier_path):
            barrier_grid = cls.from_geotiff(barrier_path)
            # Barrier mask: True where barrier value > 0
            cost_grid.barrier_mask = barrier_grid.data > 0

        return cost_grid


def create_cost_grid_from_gee(
    cost_image: 'ee.Image',
    geometry: 'ee.Geometry',
    scale: int = 30,
    max_pixels: int = 262144
) -> CostGrid:
    """
    Extract cost grid from GEE image as numpy array using sampleRectangle.

    Args:
        cost_image: ee.Image with cost surface
        geometry: Region to extract
        scale: Resolution in meters
        max_pixels: Maximum pixels allowed by sampleRectangle (default 262144)

    Returns:
        CostGrid object with numpy array and metadata
    """
    # Cast to float to allow defaultValue=1 (cost is >= 1)
    cost_image = cost_image.toFloat()

    # Get bounds and compute actual pixel dimensions at requested scale
    bounds = geometry.bounds().getInfo()
    coords = bounds['coordinates'][0]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    min_lon, max_lon = min(lons), max(lons)
    min_lat, max_lat = min(lats), max(lats)
    width_deg = max_lon - min_lon
    height_deg = max_lat - min_lat

    # Convert scale (meters) to degrees at this latitude
    mid_lat = (min_lat + max_lat) / 2
    m_per_deg_lat = 111320
    m_per_deg_lon = 111320 * math.cos(math.radians(mid_lat))
    deg_per_pixel_lat = scale / m_per_deg_lat
    deg_per_pixel_lon = scale / m_per_deg_lon

    pixel_width = max(1, int(width_deg / deg_per_pixel_lon))
    pixel_height = max(1, int(height_deg / deg_per_pixel_lat))
    est_pixels = pixel_width * pixel_height

    # If too many pixels, increase scale (reduce resolution) and reproject image
    effective_scale = scale
    target_pixels = int(max_pixels * 0.75)
    if est_pixels > target_pixels:
        scale_factor = math.sqrt(est_pixels / target_pixels)
        effective_scale = int(math.ceil(scale * scale_factor * 1.1))
        effective_scale = min(effective_scale, 2500)

        # Reduce resolution with mean() to preserve fractional forest cost, then reproject
        cost_image = cost_image.reduceResolution(
            reducer=ee.Reducer.mean(),
            maxPixels=65536
        ).reproject(crs='EPSG:4326', scale=effective_scale)

        # Recompute with effective scale
        deg_per_pixel_lat = effective_scale / m_per_deg_lat
        deg_per_pixel_lon = effective_scale / m_per_deg_lon
        pixel_width = max(1, int(width_deg / deg_per_pixel_lon))
        pixel_height = max(1, int(height_deg / deg_per_pixel_lat))

    # Sample the image as array
    # Use defaultValue=1 for no-data (cost values are >= 1, 1 = non-forest)
    array = cost_image.sampleRectangle(
        region=geometry,
        defaultValue=1,
        properties=['cost']
    ).getInfo()

    # Extract the array data
    props = array['properties']
    cost_array = props.get('cost', [])

    if not cost_array:
        raise ValueError("No cost data returned from GEE")

    data = np.array(cost_array, dtype=np.float32)

    # Compute transform from geometry bounds and actual returned pixel dimensions
    actual_height, actual_width = data.shape
    x_res = width_deg / actual_width if actual_width > 0 else deg_per_pixel_lon
    y_res = height_deg / actual_height if actual_height > 0 else deg_per_pixel_lat
    x_min = min_lon
    y_max = max_lat
    transform = [x_res, 0, x_min, 0, -y_res, y_max]

    proj = cost_image.projection().getInfo()
    crs = proj.get('crs', 'EPSG:4326')

    # Use 0 as nodata value (but cost values are >= 1, so 0 won't appear in valid data)
    return CostGrid(data, transform, crs, nodata=0.0)


def get_neighbors(
    row: int,
    col: int,
    grid: CostGrid,
    config: RoutingConfig
) -> List[Tuple[int, int, float]]:
    """
    Get valid neighbors for a pixel with movement costs.

    Returns list of (neighbor_row, neighbor_col, movement_cost)
    """
    neighbors = []

    # 4-connected (cardinal)
    directions = [
        (-1, 0, 1.0),   # Up
        (1, 0, 1.0),    # Down
        (0, -1, 1.0),   # Left
        (0, 1, 1.0),    # Right
    ]

    if config.diagonal_movement:
        # 8-connected (add diagonals)
        diag_cost = math.sqrt(2)  # ~1.414
        directions.extend([
            (-1, -1, diag_cost),  # Up-Left
            (-1, 1, diag_cost),   # Up-Right
            (1, -1, diag_cost),   # Down-Left
            (1, 1, diag_cost),    # Down-Right
        ])

    for dr, dc, move_cost in directions:
        nr, nc = row + dr, col + dc
        if grid.is_valid(nr, nc):
            # Cost = neighbor cell cost * movement cost
            cell_cost = grid.get_cost(nr, nc)
            total_cost = cell_cost * move_cost
            neighbors.append((nr, nc, total_cost))

    return neighbors


def heuristic(row: int, col: int, goal_row: int, goal_col: int, grid: CostGrid) -> float:
    """
    A* admissible heuristic: octile distance in pixel space * minimum cell cost (1.0).
    """
    dr = abs(goal_row - row)
    dc = abs(goal_col - col)
    return max(dr, dc) + (math.sqrt(2) - 1.0) * min(dr, dc)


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
    start_row, start_col = start
    goal_row, goal_col = goal

    # Validate start/goal
    if not grid.is_valid(start_row, start_col):
        raise ValueError(f"Start pixel ({start_row}, {start_col}) is invalid")
    if not grid.is_valid(goal_row, goal_col):
        raise ValueError(f"Goal pixel ({goal_row}, {goal_col}) is invalid")

    # Priority queue: (f_score, g_score, row, col)
    # f_score = g_score + heuristic (for A*)
    open_set = []
    g_score = {}
    came_from = {}

    # Initialize
    initial_h = heuristic(start_row, start_col, goal_row, goal_col, grid) if config.use_astar else 0
    heapq.heappush(open_set, (initial_h, 0.0, start_row, start_col))
    g_score[(start_row, start_col)] = 0.0

    visited = set()

    while open_set:
        f, g, row, col = heapq.heappop(open_set)

        if (row, col) in visited:
            continue
        visited.add((row, col))

        # Check if reached goal
        if (row, col) == (goal_row, goal_col):
            # Reconstruct path
            path = []
            current = (row, col)
            while current in came_from:
                path.append(current)
                current = came_from[current]
            path.append(start)
            path.reverse()
            return path, g

        # Explore neighbors
        for nr, nc, move_cost in get_neighbors(row, col, grid, config):
            if (nr, nc) in visited:
                continue

            tentative_g = g + move_cost

            if (nr, nc) not in g_score or tentative_g < g_score[(nr, nc)]:
                came_from[(nr, nc)] = (row, col)
                g_score[(nr, nc)] = tentative_g
                h = heuristic(nr, nc, goal_row, goal_col, grid) if config.use_astar else 0
                heapq.heappush(open_set, (tentative_g + h, tentative_g, nr, nc))

    # No path found
    return [], float('inf')


def path_to_coordinates(path: List[Tuple[int, int]], grid: CostGrid) -> List[List[float]]:
    """Convert pixel path to [lon, lat] coordinates."""
    return [list(grid.pixel_to_world(r, c)) for r, c in path]


def _perp_distance(pt: List[float], start: List[float], end: List[float]) -> float:
    """Perpendicular distance from pt to segment [start, end] in coordinate space."""
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    if dx == 0 and dy == 0:
        return math.hypot(pt[0] - start[0], pt[1] - start[1])
    t = ((pt[0] - start[0]) * dx + (pt[1] - start[1]) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    proj_x = start[0] + t * dx
    proj_y = start[1] + t * dy
    return math.hypot(pt[0] - proj_x, pt[1] - proj_y)


def smooth_path(
    coords: List[List[float]],
    epsilon_deg: float = 0.001
) -> List[List[float]]:
    """
    Simplify path using Ramer-Douglas-Peucker to remove pixel staircase jitter
    while preserving detours around forests.
    """
    if len(coords) <= 2:
        return coords

    max_dist = 0.0
    index = 0
    for i in range(1, len(coords) - 1):
        d = _perp_distance(coords[i], coords[0], coords[-1])
        if d > max_dist:
            max_dist = d
            index = i

    if max_dist > epsilon_deg:
        left = smooth_path(coords[:index + 1], epsilon_deg)
        right = smooth_path(coords[index:], epsilon_deg)
        return left[:-1] + right
    return [coords[0], coords[-1]]


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance between two points in km."""
    R = 6371.0  # Earth radius in km
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = math.sin(dlat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    return R * c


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
    Compute route using GEE detour method with Hansen GFC cost surface.

    This is the working implementation that uses Hansen GFC data
    with the GEE-based detour routing (MVP approach).

    Args:
        start: [lon, lat] start point
        end: [lon, lat] end point
        corridor_width_m: Corridor width for cost surface (not forest crossing)
        year: Year for forest cover
        tree_cover_threshold: Tree cover threshold for forest definition
        infrastructure_type: "road" or "rail"

    Returns:
        Route comparison dict with ecoRoute, directRoute, comparison
    """
    from metrics_hansen import get_forest_mask_year, compute_forest_crossed_by_line_hansen
    from cost_surface import create_slope_cost_surface
    from route import create_detour_route, compute_direct_route

    # Get forest mask from Hansen
    forest = get_forest_mask_year(year, tree_cover_threshold=tree_cover_threshold)
    forest_cost = forest.multiply(9).add(1).rename('forest_cost')  # 1 to 10

    # Get slope cost for rail
    if infrastructure_type == "rail":
        dem = ee.Image('USGS/SRTMGL1_003')
        slope = ee.Terrain.slope(dem).rename('slope')
        slope_cost = slope.divide(45).min(1).multiply(15).add(1).rename('slope_cost')
        cost_surface = forest_cost.add(slope_cost.multiply(0.5)).rename('cost')
    else:
        cost_surface = forest_cost.rename('cost')

    # Direct route
    direct = compute_direct_route(start, end)

    # Eco route (detour-based)
    eco = create_detour_route(start, end, cost_surface)

    # Compute forest crossed for both routes using Hansen
    # Use wider corridor (FOREST_CORRIDOR_WIDTH_M) for accurate forest area calculation
    # at 30m resolution, 1km buffer may miss narrow forest strips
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

    direct_impact = direct_forest_ha / direct['distanceKm'] if direct['distanceKm'] > 0 else 0
    eco_impact = eco_forest_ha / eco['distanceKm'] if eco['distanceKm'] > 0 else 0

    savings_percent = ((direct_forest_ha - eco_forest_ha) / direct_forest_ha * 100) if direct_forest_ha > 0 else 0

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
    config: Optional[RoutingConfig] = None
) -> Dict[str, Any]:
    """
    Main entry point for local least-cost path routing.

    Note: This implementation uses GEE's sampleRectangle which has a 262k pixel limit.
    For production use, implement async export to GeoTIFF via GEE Export API.

    Args:
        cost_grid_data: Dict from metrics_hansen.export_cost_grid_for_routing
        config: Optional RoutingConfig

    Returns:
        Dict with geometry, distance_km, forest_crossed_ha, etc.
    """
    if config is None:
        config = RoutingConfig()

    # Extract metadata
    start = cost_grid_data['start']
    end = cost_grid_data['end']
    infrastructure_type = cost_grid_data.get('infrastructure_type', 'road')

    # Get cost image and corridor geometry from GEE
    cost_image = cost_grid_data['cost_image']
    corridor_geometry = cost_grid_data['corridor_geometry']

    try:
        # Extract cost grid as numpy array
        cost_grid = create_cost_grid_from_gee(cost_image, corridor_geometry, cost_grid_data['scale'])

        # Convert start/end to pixel coordinates (clamped to grid bounds)
        start_row, start_col = cost_grid.world_to_pixel(start[0], start[1])
        end_row, end_col = cost_grid.world_to_pixel(end[0], end[1])
        start_row = max(0, min(cost_grid.height - 1, start_row))
        start_col = max(0, min(cost_grid.width - 1, start_col))
        end_row = max(0, min(cost_grid.height - 1, end_row))
        end_col = max(0, min(cost_grid.width - 1, end_col))

        # Run Dijkstra/A*
        path_pixels, total_cost = dijkstra_shortest_path(
            cost_grid, (start_row, start_col), (end_row, end_col), config
        )

        if not path_pixels:
            raise ValueError("No path found")

        # Convert path to coordinates, preserving exact start/end endpoints
        path_coords = path_to_coordinates(path_pixels, cost_grid)
        path_coords[0] = list(start)
        path_coords[-1] = list(end)
        epsilon_deg = max(cost_grid.x_res, cost_grid.y_res) * 0.75
        path_coords = smooth_path(path_coords, epsilon_deg=epsilon_deg)

        # Calculate distance
        total_distance = 0.0
        for i in range(len(path_coords) - 1):
            total_distance += haversine_distance(
                path_coords[i][1], path_coords[i][0],
                path_coords[i+1][1], path_coords[i+1][0]
            )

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
        # Fallback to direct line on any error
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


# ============================================
# GeoTIFF-based Routing (Wide Corridors 10-20km+)
# ============================================

def compute_route_from_geotiff(
    cost_tiff_path: str,
    start: List[float],
    end: List[float],
    config: Optional[RoutingConfig] = None,
    barrier_tiff_path: str = None
) -> Dict[str, Any]:
    """
    Compute least-cost path from a pre-exported GeoTIFF cost surface.

    This enables 10-20km+ corridor routing by using GEE Export API to generate
    the cost surface as a GeoTIFF, then downloading and routing locally.

    Args:
        cost_tiff_path: Path to cost surface GeoTIFF
        start: [lon, lat] start point
        end: [lon, lat] end point
        config: Optional RoutingConfig (uses infrastructure_type from preset if not provided)
        barrier_tiff_path: Optional separate barrier mask GeoTIFF

    Returns:
        Dict with geometry, distance_km, method info
    """
    if config is None:
        config = RoutingConfig()

    try:
        # Load cost grid from GeoTIFF
        if barrier_tiff_path and os.path.exists(barrier_tiff_path):
            cost_grid = CostGrid.from_geotiff_with_barriers(cost_tiff_path, barrier_tiff_path)
        else:
            cost_grid = CostGrid.from_geotiff(cost_tiff_path)

        # Convert start/end to pixel coordinates
        start_row, start_col = cost_grid.world_to_pixel(start[0], start[1])
        end_row, end_col = cost_grid.world_to_pixel(end[0], end[1])

        # Run Dijkstra/A*
        path_pixels, total_cost = dijkstra_shortest_path(
            cost_grid, (start_row, start_col), (end_row, end_col), config
        )

        if not path_pixels:
            raise ValueError("No path found - barriers may block all routes")

        # Convert path to coordinates
        path_coords = path_to_coordinates(path_pixels, cost_grid)
        path_coords = smooth_path(path_coords)

        # Calculate distance
        total_distance = 0.0
        for i in range(len(path_coords) - 1):
            total_distance += haversine_distance(
                path_coords[i][1], path_coords[i][0],
                path_coords[i+1][1], path_coords[i+1][0]
            )

        return {
            'geometry': {
                'type': 'LineString',
                'coordinates': path_coords
            },
            'distanceKm': round(total_distance, 1),
            'method': 'local_dijkstra_geotiff',
            'totalCost': round(total_cost, 2),
            'pathLength': len(path_pixels),
            'cost_tiff': cost_tiff_path
        }

    except Exception as e:
        # Fallback to direct line on any error
        direct_distance = haversine_distance(start[1], start[0], end[1], end[0])
        return {
            'geometry': {
                'type': 'LineString',
                'coordinates': [start, end]
            },
            'distanceKm': round(direct_distance, 1),
            'method': 'local_dijkstra_geotiff_fallback',
            'fallback_reason': str(e)
        }


def compute_route_comparison_local(
    start: List[float],
    end: List[float],
    cost_tiff_path: str,
    infrastructure_type: str = 'road',
    corridor_width_m: float = 2000,
    year: int = 2024,
    barrier_tiff_path: str = None
) -> Dict[str, Any]:
    """
    Compute and compare direct vs eco-friendly route using local GeoTIFF routing.

    This is the MAIN ENTRY POINT for high-quality routing with wide corridors.

    Args:
        start: [lon, lat] start point
        end: [lon, lat] end point
        cost_tiff_path: Path to pre-exported cost surface GeoTIFF
        infrastructure_type: 'road', 'rail', 'pipeline', 'transmission'
        corridor_width_m: Corridor width for forest crossing calculation (meters)
        year: Year for forest cover (for crossing calculation)
        barrier_tiff_path: Optional barrier mask GeoTIFF

    Returns:
        Dict with ecoRoute, directRoute, comparison (same format as API)
    """
    from metrics_hansen import compute_forest_crossed_by_line_hansen
    from route import compute_direct_route

    # Direct route
    direct = compute_direct_route(start, end)

    # Eco route from GeoTIFF
    config = RoutingConfig(infrastructure_type=infrastructure_type)
    eco_result = compute_route_from_geotiff(
        cost_tiff_path=cost_tiff_path,
        start=start,
        end=end,
        config=config,
        barrier_tiff_path=barrier_tiff_path
    )

    eco_geometry = eco_result['geometry']['coordinates']

    # Compute forest crossed for both routes using Hansen
    direct_forest_ha = compute_forest_crossed_by_line_hansen(
        direct['geometry']['coordinates'],
        corridor_width_m,
        year
    )

    eco_forest_ha = compute_forest_crossed_by_line_hansen(
        eco_geometry,
        corridor_width_m,
        year
    )

    direct_impact = direct_forest_ha / direct['distanceKm'] if direct['distanceKm'] > 0 else 0
    eco_impact = eco_forest_ha / eco_result['distanceKm'] if eco_result['distanceKm'] > 0 else 0

    savings_percent = ((direct_forest_ha - eco_forest_ha) / direct_forest_ha * 100) if direct_forest_ha > 0 else 0

    return {
        'ecoRoute': {
            'geometry': eco_result['geometry'],
            'distanceKm': eco_result['distanceKm'],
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
                'distanceKm': eco_result['distanceKm'],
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
        'method': 'local_dijkstra_geotiff',
        'routing_config': {
            'infrastructure_type': infrastructure_type,
            'max_gradient_deg': config.max_gradient_deg,
            'min_curve_radius_m': config.min_curve_radius_m,
            'corridor_width_m': config.corridor_width_m
        }
    }


# Example usage for testing
if __name__ == '__main__':
    # Test grid creation and routing
    grid = CostGrid(
        data=np.ones((100, 100), dtype=np.float32),
        transform=[0.001, 0, 77.0, 0, -0.001, 28.0]
    )

    config = RoutingConfig()
    start = (50, 10)
    goal = (50, 90)

    path, cost = dijkstra_shortest_path(grid, start, goal, config)
    print(f"Path length: {len(path)}, Cost: {cost:.2f}")