"""
Forest Metrics Module (Hansen GFC) — Reusable GEE functions using Hansen Global Forest Change.

This module uses Hansen GFC v1.13 (2025) for consistent 30m forest cover and
loss detection across India (2000-2024):
- treecover2000: Tree canopy cover % in year 2000 (0-100)
- loss: Forest loss 2000-2024 (1 = loss detected)
- gain: Cumulative forest gain 2000-2012+ (1 = gain detected)
- lossyear: Year of loss (0 = no loss, 1-24 = year 2001-2024)
- datamask: Data quality mask

Runs in: GEE
    All masking, connected-components MMU filtering, area reductions, and
    multi-factor routing cost surfaces execute server-side in Google Earth
    Engine (GEE). Only small summary JSON/floats are pulled locally, except
    `export_cost_grid_for_routing` which prepares a bounded (<262,144 px)
    multi-band corridor image for local Dijkstra/A* routing in `route_local.py`.

Reference: Hansen et al. 2013, updated annually.
"""

import math
import ee
from typing import Dict, Any, List, Optional, Tuple, cast

# Pinned Earth Engine dataset identifiers
HANSEN_GFC = 'UMD/hansen/global_forest_change_2025_v1_13'
SENTINEL2_COLLECTION = 'COPERNICUS/S2_SR_HARMONIZED'
SRTM_DEM = 'USGS/SRTMGL1_003'
WDPA_COLLECTION = 'WCMC/WDPA/current/polygons'
JRC_WATER = 'JRC/GSW1_4/GlobalSurfaceWater'

# Configuration
DEFAULT_TREE_COVER_THRESHOLD = 30  # % tree cover in 2000 to define "forest" (matches webmap/backend/main.py)
MIN_MAPPING_UNIT_HA = 0.5  # Minimum mapping unit in hectares (0.5 ha = 5000 m² = ~6 pixels at 30m)
PERSISTENCE_YEARS = 2  # Stand-replacement confirmation metadata
GAIN_APPLICATION_START_YEAR = 2012  # Hansen cumulative gain is not annual; apply only from 2012+
MAX_SAMPLE_RECTANGLE_PIXELS = 262144  # Hard GEE sampleRectangle pixel limit
SAFE_ROUTING_PIXELS = 220000  # Safety margin under MAX_SAMPLE_RECTANGLE_PIXELS

# India bounds
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]


def get_india_geometry() -> ee.Geometry:
    """Returns India boundary as EE Geometry (lazy initialization)."""
    return cast(ee.Geometry, ee.Geometry.Rectangle(INDIA_BOUNDS))


def get_hansen_image(region: Optional[ee.Geometry] = None) -> ee.Image:
    """Get Hansen GFC image clipped to region."""
    if region is None:
        region = get_india_geometry()
    return cast(ee.Image, ee.Image(HANSEN_GFC).clip(region))


def get_forest_mask_2000(
    region: Optional[ee.Geometry] = None,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD
) -> ee.Image:
    """
    Get forest mask for year 2000 based on tree cover threshold.

    Args:
        region: Region of interest
        tree_cover_threshold: Minimum % tree cover in 2000 to define as forest (default 30%)

    Returns:
        Binary image (1 = forest in 2000, 0 = non-forest)
    """
    if region is None:
        region = get_india_geometry()
    hansen = get_hansen_image(region)
    treecover2000 = hansen.select('treecover2000')
    datamask = hansen.select('datamask')

    # Forest = tree cover >= threshold AND valid land data
    forest = treecover2000.gte(tree_cover_threshold).And(datamask.eq(1)).rename('forest_2000')
    return cast(ee.Image, forest)


def get_forest_mask_year(
    year: int,
    region: Optional[ee.Geometry] = None,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD
) -> ee.Image:
    """
    Get forest mask for a specific year (2000-2024).

    Hansen GFC `gain` is a single cumulative layer (not annual), so applying it to
    early historical years (2001-2011) would falsely inflate past forest cover.
    Therefore:
    - year == 2000: baseline treecover2000 >= threshold
    - 2001 <= year < 2012: forest_2000 minus cumulative loss up to `year`
    - year >= 2012: forest_2000 minus cumulative loss up to `year`, plus cumulative gain

    Args:
        year: Target year (2000-2024)
        region: Region of interest
        tree_cover_threshold: Minimum % tree cover in 2000 to define as forest

    Returns:
        Binary image (1 = forest in target year, 0 = non-forest)
    """
    if year < 2000 or year > 2024:
        raise ValueError(f"Year must be between 2000 and 2024, got {year}")

    hansen = get_hansen_image(region)
    forest_2000 = get_forest_mask_2000(region, tree_cover_threshold)
    loss = hansen.select('loss')
    gain = hansen.select('gain')
    lossyear = hansen.select('lossyear')

    if year == 2000:
        return forest_2000

    # Loss up to target year (lossyear is 1-24 for 2001-2024)
    loss_up_to_year = lossyear.lte(year - 2000).And(lossyear.gt(0))
    loss_mask = loss.And(loss_up_to_year)

    forest = forest_2000.And(loss_mask.Not())
    if year >= GAIN_APPLICATION_START_YEAR:
        forest = forest.Or(gain)

    return cast(ee.Image, forest.rename(f'forest_{year}'))


def get_canopy_cover_year(
    year: int,
    region: Optional[ee.Geometry] = None,
    min_display_pct: int = 10,
) -> ee.Image:
    """
    Get continuous Hansen GFC tree canopy cover % (0-100) for a target year,
    masked below `min_display_pct` so non-forest stays transparent.
    """
    if year < 2000 or year > 2024:
        raise ValueError(f"Year must be between 2000 and 2024, got {year}")

    hansen = get_hansen_image(region)
    treecover2000 = hansen.select('treecover2000').toFloat()
    datamask = hansen.select('datamask')
    loss = hansen.select('loss')
    gain = hansen.select('gain')
    lossyear = hansen.select('lossyear')

    if year == 2000:
        cover = treecover2000
    else:
        loss_mask = loss.And(lossyear.lte(year - 2000)).And(lossyear.gt(0))
        cover = treecover2000.where(loss_mask, 0)
        if year >= GAIN_APPLICATION_START_YEAR:
            cover = cover.where(gain, treecover2000.max(30))

    cover = cover.updateMask(datamask.eq(1)).updateMask(cover.gte(min_display_pct))
    return cast(ee.Image, cover.rename(f'canopy_{year}'))


def get_annual_loss_mask(
    year: int,
    region: Optional[ee.Geometry] = None,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    min_mapping_unit_ha: float = MIN_MAPPING_UNIT_HA,
    persistence_years: int = PERSISTENCE_YEARS
) -> ee.Image:
    """
    Get annual forest loss mask for a specific year with Minimum Mapping Unit (MMU) filter.

    Hansen `lossyear` records the year of stand-replacement disturbance (inherently
    persistent in the dataset); the MMU connected-components filter removes small
    isolated patches below `min_mapping_unit_ha` (at 30m: 0.09 ha/pixel).

    Args:
        year: Year of loss (2001-2024)
        region: Region of interest
        tree_cover_threshold: Minimum % tree cover in 2000 to define as forest
        min_mapping_unit_ha: Minimum patch size in hectares
        persistence_years: Recorded in methodology metadata (Hansen lossyear is stand-replacing)

    Returns:
        Binary masked image (1 = confirmed loss in that year, masked elsewhere)
    """
    if year < 2001 or year > 2024:
        raise ValueError(f"Loss year must be between 2001 and 2024, got {year}")

    hansen = get_hansen_image(region)
    lossyear = hansen.select('lossyear')
    forest_2000 = get_forest_mask_2000(region, tree_cover_threshold)

    # Base loss for this year
    loss_this_year = lossyear.eq(year - 2000).rename(f'loss_{year}')

    # Apply Minimum Mapping Unit (MMU) via 8-connected components
    # 30m pixel = 900 m² = 0.09 ha -> round(0.5 / 0.09) = 6 pixels
    if min_mapping_unit_ha > 0:
        min_pixels = max(1, round(min_mapping_unit_ha / 0.09))

        cc = loss_this_year.connectedComponents(
            connectedness=ee.Kernel.square(1),
            maxSize=256
        )
        patch_area = cc.select('labels').connectedPixelCount(256, False)
        loss_this_year = loss_this_year.updateMask(patch_area.gte(min_pixels))

    # Mask to 2000 forest extent (only count loss in areas that were forest)
    loss_this_year = loss_this_year.updateMask(forest_2000)

    return cast(ee.Image, loss_this_year)


def get_forest_loss_area_ha(
    geometry: ee.Geometry,
    year_start: int = 2001,
    year_end: int = 2024,
    region: Optional[ee.Geometry] = None,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    min_mapping_unit_ha: float = MIN_MAPPING_UNIT_HA,
    persistence_years: int = PERSISTENCE_YEARS
) -> Dict[str, Any]:
    """
    Compute annual forest loss area for each year in range in a single batched GEE reduction.

    Returns:
        Dict with loss per year, total loss, average annual loss, and CRS/resolution metadata
    """
    year_start = max(2001, min(int(year_start), 2024))
    year_end = max(2001, min(int(year_end), 2024))

    if year_start > year_end:
        return {
            'annualLossByYear': {},
            'totalLossHa': 0.0,
            'avgAnnualLossHa': 0.0,
            'yearsAnalyzed': [],
            'treeCoverThreshold': tree_cover_threshold,
            'minMappingUnitHa': min_mapping_unit_ha,
            'persistenceYears': persistence_years,
            'resolution': '30m',
            'crs': 'EPSG:4326 (areas via WGS84 ellipsoidal pixelArea)',
            'areaUnit': 'ha'
        }

    loss_bands = [
        get_annual_loss_mask(
            year, region, tree_cover_threshold, min_mapping_unit_ha, persistence_years
        ).unmask(0).rename(f'loss_{year}')
        for year in range(year_start, year_end + 1)
    ]

    multi_loss = ee.Image.cat(loss_bands)
    area_img = multi_loss.multiply(ee.Image.pixelArea()).divide(10000)
    stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=geometry,
        scale=30,  # Hansen native 30m resolution
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    loss_areas: Dict[int, float] = {}
    total_loss = 0.0
    for year in range(year_start, year_end + 1):
        loss_ha = float(stats.get(f'loss_{year}') or 0.0)
        loss_areas[year] = round(loss_ha, 2)
        total_loss += loss_ha

    num_years = year_end - year_start + 1
    avg_annual_loss = total_loss / num_years if num_years > 0 else 0.0

    return {
        'annualLossByYear': loss_areas,
        'totalLossHa': round(total_loss, 2),
        'avgAnnualLossHa': round(avg_annual_loss, 2),
        'yearsAnalyzed': list(range(year_start, year_end + 1)),
        'treeCoverThreshold': tree_cover_threshold,
        'minMappingUnitHa': min_mapping_unit_ha,
        'persistenceYears': persistence_years,
        'resolution': '30m',
        'crs': 'EPSG:4326 (areas via WGS84 ellipsoidal pixelArea)',
        'areaUnit': 'ha'
    }


def compute_forest_area_ha(
    forest_mask: ee.Image,
    geometry: ee.Geometry,
    scale: int = 30
) -> float:
    """Compute forest area in hectares from a binary forest mask using ellipsoidal pixelArea."""
    area_img = forest_mask.multiply(ee.Image.pixelArea()).divide(10000)

    stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=geometry,
        scale=scale,
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    for _, value in stats.items():
        return float(value) if value is not None else 0.0
    return 0.0


def compute_total_area_ha(geometry: ee.Geometry) -> float:
    """Compute total area of a geometry in hectares using WGS84 geodesic area."""
    area_m2 = geometry.area().getInfo()
    return float(area_m2 or 0.0) / 10000.0


def compute_metrics_hansen(
    geometry: Any,
    year_start: int = 2000,
    year_end: int = 2024,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    min_mapping_unit_ha: float = MIN_MAPPING_UNIT_HA,
    persistence_years: int = PERSISTENCE_YEARS,
    region: Optional[ee.Geometry] = None
) -> Dict[str, Any]:
    """
    Compute forest metrics using Hansen GFC data with batched GEE reductions.

    Executes only 3 GEE `.getInfo()` calls regardless of year span:
    1. Bounds validation + geodesic area
    2. Batched multi-band annual forest area (`ee.Image.cat`)
    3. Batched multi-band annual loss area (`ee.Image.cat`)

    Args:
        geometry: GeoJSON geometry dict or ee.Geometry
        year_start: Start year (2000-2024)
        year_end: End year (2000-2024)
        tree_cover_threshold: % tree cover in 2000 to define forest (default 30%)
        min_mapping_unit_ha: Minimum patch size for loss detection (default 0.5 ha)
        persistence_years: Loss confirmation period metadata
        region: Optional GEE region for bounding

    Returns:
        Dict with forestAreaHa, forestCoverPct, annualLossHa, netChangeHa,
        trendData, lossDetail, and methodology metadata
    """
    ee_geom = geometry if isinstance(geometry, ee.Geometry) else ee.Geometry(geometry)

    if region is None:
        region = get_india_geometry()

    # Clamp years to valid range
    year_start = max(2000, min(int(year_start), 2024))
    year_end = max(2000, min(int(year_end), 2024))
    if year_start > year_end:
        raise ValueError(f"year_start ({year_start}) must be <= year_end ({year_end})")

    # Validate bounds and compute total geodesic area in 1 GEE round-trip
    geom_meta = ee.Dictionary({
        'bounds': ee_geom.bounds(),
        'area_m2': ee_geom.area()
    }).getInfo() or {}

    bounds = geom_meta.get('bounds') or {}
    coords = bounds['coordinates'][0]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    if (min(lons) < INDIA_BOUNDS[0] or max(lons) > INDIA_BOUNDS[2] or
            min(lats) < INDIA_BOUNDS[1] or max(lats) > INDIA_BOUNDS[3]):
        raise ValueError("Geometry must be within India bounds")

    total_area_ha = float(geom_meta.get('area_m2') or 0.0) / 10000.0

    # Batch compute annual forest cover for all years in 1 reduceRegion call
    forest_bands = [
        get_forest_mask_year(year, region, tree_cover_threshold).unmask(0).rename(f'forest_{year}')
        for year in range(year_start, year_end + 1)
    ]
    multi_forest = ee.Image.cat(forest_bands)
    forest_area_img = multi_forest.multiply(ee.Image.pixelArea()).divide(10000)

    area_stats = forest_area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=ee_geom,
        scale=30,
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    trend_data = []
    for year in range(year_start, year_end + 1):
        forest_area_ha = float(area_stats.get(f'forest_{year}') or 0.0)
        cover_pct = (forest_area_ha / total_area_ha * 100.0) if total_area_ha > 0 else 0.0
        trend_data.append({
            'year': year,
            'forestAreaHa': round(forest_area_ha, 2),
            'forestCoverPct': round(cover_pct, 2)
        })

    forest_area_end = trend_data[-1]['forestAreaHa'] if trend_data else 0.0
    forest_cover_end = trend_data[-1]['forestCoverPct'] if trend_data else 0.0

    # Batch annual loss with MMU (only for years where loss is detectable)
    loss_start = max(year_start, 2001)
    loss_end = min(year_end, 2024)

    loss_detail: Dict[str, Any] = {
        'annualLossByYear': {},
        'totalLossHa': 0.0,
        'avgAnnualLossHa': 0.0
    }
    if loss_start <= loss_end:
        loss_detail = get_forest_loss_area_ha(
            ee_geom, loss_start, loss_end, region,
            tree_cover_threshold, min_mapping_unit_ha, persistence_years
        )

    net_change = trend_data[-1]['forestAreaHa'] - trend_data[0]['forestAreaHa'] if len(trend_data) >= 2 else 0.0

    return {
        'forestAreaHa': forest_area_end,
        'forestCoverPct': forest_cover_end,
        'annualLossHa': loss_detail['avgAnnualLossHa'],
        'netChangeHa': round(net_change, 2),
        'trendData': trend_data,
        'lossDetail': loss_detail,
        'methodology': {
            'dataset': 'Hansen GFC v1.13 (2025)',
            'datasetId': HANSEN_GFC,
            'resolution': '30m',
            'scaleMeters': 30,
            'treeCoverThreshold': tree_cover_threshold,
            'minMappingUnitHa': min_mapping_unit_ha,
            'persistenceYears': persistence_years,
            'crs': 'EPSG:4326 (areas via WGS84 ellipsoidal pixelArea)',
            'areaMethod': 'GEE ee.Image.pixelArea() ellipsoidal area / geodesic geometry.area()',
            'areaUnit': 'ha',
            'gainHandling': f'Cumulative gain applied only for year >= {GAIN_APPLICATION_START_YEAR}',
            'yearsAvailable': '2000-2024'
        },
        'scaleUsed': 30
    }


def compute_forest_crossed_by_line_hansen(
    line_coords: List[List[float]],
    corridor_width_m: float = 1000,
    year: int = 2024,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    region: Optional[ee.Geometry] = None
) -> float:
    """
    Compute forest area (ha) crossed by a line with buffer corridor using Hansen GFC.

    Args:
        line_coords: List of [lon, lat] coordinates defining the line
        corridor_width_m: Buffer width in meters
        year: Year for forest cover (2000-2024)
        tree_cover_threshold: Tree cover threshold for forest definition
        region: Optional GEE region for bounding

    Returns:
        Forest area in hectares within the corridor
    """
    if region is None:
        region = get_india_geometry()

    line = ee.Geometry.LineString(line_coords)
    corridor = line.buffer(corridor_width_m)

    forest = get_forest_mask_year(year, region, tree_cover_threshold)
    forest_area = forest.multiply(ee.Image.pixelArea()).divide(10000).reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=corridor,
        scale=30,
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    for _, value in forest_area.items():
        return float(value) if value is not None else 0.0
    return 0.0


def _compute_adaptive_corridor(
    start: List[float],
    end: List[float],
    buffer_km: float,
    routing_scale: int,
    max_pixels: int = SAFE_ROUTING_PIXELS
) -> Dict[str, Any]:
    """
    Compute bounding rectangle, adaptive scale, and analytical affine transform
    with zero GEE round-trips while keeping pixel count safely under 262,144.
    """
    mid_lat = (start[1] + end[1]) / 2.0
    m_per_deg_lat = 111320.0
    m_per_deg_lon = max(1e-6, 111320.0 * math.cos(math.radians(mid_lat)))

    effective_buffer_km = max(1.0, float(buffer_km))
    effective_scale = max(30, int(routing_scale))

    def _dims(buf_km: float, scale_m: int) -> Tuple[float, float, float, float, float, float]:
        buf_lat = (buf_km * 1000.0) / m_per_deg_lat
        buf_lon = (buf_km * 1000.0) / m_per_deg_lon
        min_lon = max(INDIA_BOUNDS[0], min(start[0], end[0]) - buf_lon)
        max_lon = min(INDIA_BOUNDS[2], max(start[0], end[0]) + buf_lon)
        min_lat = max(INDIA_BOUNDS[1], min(start[1], end[1]) - buf_lat)
        max_lat = min(INDIA_BOUNDS[3], max(start[1], end[1]) + buf_lat)
        px_w = max(1.0, (max_lon - min_lon) * m_per_deg_lon / scale_m)
        px_h = max(1.0, (max_lat - min_lat) * m_per_deg_lat / scale_m)
        return min_lon, min_lat, max_lon, max_lat, px_w, px_h

    min_lon, min_lat, max_lon, max_lat, px_w, px_h = _dims(effective_buffer_km, effective_scale)
    est_pixels = px_w * px_h

    if est_pixels > max_pixels:
        scale_factor = math.sqrt(est_pixels / max_pixels)
        effective_scale = min(2000, int(math.ceil(effective_scale * scale_factor)))
        min_lon, min_lat, max_lon, max_lat, px_w, px_h = _dims(effective_buffer_km, effective_scale)
        est_pixels = px_w * px_h

        # If still over limit at 2000m scale, shrink buffer_km down to keep under limit
        if est_pixels > max_pixels and effective_buffer_km > 1.0:
            shrink = math.sqrt(max_pixels / est_pixels)
            effective_buffer_km = max(1.0, round(effective_buffer_km * shrink, 2))
            min_lon, min_lat, max_lon, max_lat, px_w, px_h = _dims(effective_buffer_km, effective_scale)

    deg_per_px_lon = effective_scale / m_per_deg_lon
    deg_per_px_lat = effective_scale / m_per_deg_lat
    transform = [deg_per_px_lon, 0.0, min_lon, 0.0, -deg_per_px_lat, max_lat]

    return {
        'bounds': [min_lon, min_lat, max_lon, max_lat],
        'effective_scale': effective_scale,
        'effective_buffer_km': effective_buffer_km,
        'transform': transform,
        'est_pixels': int(px_w * px_h),
    }


def export_cost_grid_for_routing(
    start: List[float],
    end: List[float],
    buffer_km: float = 5.0,
    year: int = 2024,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    infrastructure_type: str = "road",
    region: Optional[ee.Geometry] = None,
    routing_scale: int = 100,
    include_slope: bool = True,
    include_components: bool = False
) -> Dict[str, Any]:
    """
    Prepare a multi-factor, multi-band GEE cost grid for local Dijkstra/A* routing.

    Combines:
    1. Continuous forest canopy cost from Hansen GFC (`treecover2000` updated for
       loss up to `year` and gain for `year >= 2012`)
    2. Protected area penalty from WDPA (`WCMC/WDPA/current/polygons`)
    3. Water/river crossing penalty from JRC Global Surface Water (`JRC/GSW1_4/GlobalSurfaceWater`)
    4. Terrain slope penalty from SRTM (`USGS/SRTMGL1_003`) for road, rail, pipeline, and transmission

    When `include_slope=True` (default) and `include_components=False`, exports a
    two-band image (`['cost', 'slope']`) so `route_local.create_cost_grid_from_gee`
    pulls both arrays in a single `sampleRectangle` round-trip.
    When `include_components=True`, exports a five-band image
    (`['cost', 'slope', 'forest_cost', 'protected_cost', 'water_cost']` when
    `include_slope=True`), where `'forest_cost'` is excess forest cost `>= 0`
    (`forest_cost - 1.0`) so `1.0 + forest_weight * forest_cost +
    protected_weight * protected_cost + river_weight * water_cost + slope_penalty`
    composes cleanly without double-counting the 1.0 baseline.

    Args:
        start: [lon, lat] start point
        end: [lon, lat] end point
        buffer_km: Corridor half-width around line (km, default 5.0; auto-scales under 262k px)
        year: Target year for forest cover (2000-2024)
        tree_cover_threshold: Canopy % threshold defining dense forest (default 30%)
        infrastructure_type: "road", "rail", "railway", "pipeline", or "transmission"
        region: Optional GEE region
        routing_scale: Target resolution in meters (auto-scaled if corridor > 220k pixels)
        include_slope: Include `'slope'` band (degrees) alongside `'cost'`
        include_components: Include `'forest_cost'` (excess >= 0), `'protected_cost'`,
            and `'water_cost'` bands for local preset/weight recomposition

    Returns:
        Dict with lazy `cost_image`, `corridor_geometry`, `bounds`, `crs`, `transform`,
        `scale`, and routing metadata (0 GEE `.getInfo()` calls during setup).
    """
    year = max(2000, min(int(year), 2024))
    infra = (infrastructure_type or "road").lower()
    is_rail = infra in ("rail", "railway")

    corridor_info = _compute_adaptive_corridor(start, end, buffer_km, routing_scale)
    min_lon, min_lat, max_lon, max_lat = corridor_info['bounds']
    effective_scale = corridor_info['effective_scale']
    effective_buffer_km = corridor_info['effective_buffer_km']

    corridor = ee.Geometry.Rectangle(
        [min_lon, min_lat, max_lon, max_lat],
        proj='EPSG:4326',
        geodesic=False
    )
    clip_region = region if region is not None else corridor.buffer(2000)

    # 1. Continuous forest canopy cover cost (Hansen GFC)
    hansen = ee.Image(HANSEN_GFC).clip(clip_region)
    treecover2000 = hansen.select('treecover2000').toFloat()
    datamask = hansen.select('datamask')
    loss = hansen.select('loss')
    gain = hansen.select('gain')
    lossyear = hansen.select('lossyear')

    if year == 2000:
        effective_cover = treecover2000
    else:
        loss_mask = loss.And(lossyear.lte(year - 2000)).And(lossyear.gt(0))
        effective_cover = treecover2000.where(loss_mask, 0)
        if year >= GAIN_APPLICATION_START_YEAR:
            effective_cover = effective_cover.where(gain, treecover2000.max(tree_cover_threshold))

    effective_cover = effective_cover.updateMask(datamask.eq(1)).unmask(0)

    # Continuous cost: 1..5 below threshold, 30..100 at/above threshold
    thresh = max(1.0, float(tree_cover_threshold))
    non_forest_cost = ee.Image.constant(1.0).add(
        effective_cover.divide(thresh).min(1.0).multiply(4.0)
    )
    dense_forest_cost = ee.Image.constant(30.0).add(
        effective_cover.subtract(thresh).max(0).divide(max(1.0, 100.0 - thresh)).multiply(70.0)
    )
    forest_cost = (non_forest_cost.where(effective_cover.gte(thresh), dense_forest_cost)
                   .reduceResolution(reducer=ee.Reducer.mean(), maxPixels=65536)
                   .reproject(crs='EPSG:4326', scale=effective_scale)
                   .rename('forest_cost'))

    # 2. Protected areas cost (WDPA filtered to India)
    wdpa = (
        ee.FeatureCollection(WDPA_COLLECTION)
        .filter(ee.Filter.eq('PARENT_ISO', 'IND'))
        .filterBounds(corridor)
    )
    protected_mask = (wdpa.reduceToImage(properties=['WDPAID'], reducer=ee.Reducer.first())
                      .gt(0)
                      .unmask(0)
                      .reproject(crs='EPSG:4326', scale=effective_scale))
    protected_cost = protected_mask.multiply(200.0).rename('protected_cost')

    # 3. Water / rivers cost (JRC Global Surface Water)
    water_occ = (ee.Image(JRC_WATER)
                 .select('occurrence')
                 .clip(clip_region)
                 .unmask(0)
                 .reduceResolution(reducer=ee.Reducer.mean(), maxPixels=65536)
                 .reproject(crs='EPSG:4326', scale=effective_scale))
    water_cost = (water_occ.where(water_occ.lt(20), 0)
                  .divide(100.0)
                  .multiply(80.0)
                  .rename('water_cost'))

    # 4. Terrain slope (SRTM DEM)
    dem = ee.Image(SRTM_DEM).clip(corridor.buffer(1000))
    slope_deg = (ee.Terrain.slope(dem)
                 .reduceResolution(reducer=ee.Reducer.mean(), maxPixels=65536)
                 .reproject(crs='EPSG:4326', scale=effective_scale)
                 .unmask(0.0)
                 .toFloat()
                 .rename('slope'))

    if is_rail:
        slope_cost = slope_deg.divide(15.0).min(1.0).multiply(50.0)
    else:
        slope_cost = slope_deg.divide(45.0).min(1.0).multiply(20.0)

    total_cost = (forest_cost
                  .add(protected_cost)
                  .add(water_cost)
                  .add(slope_cost)
                  .max(1.0)
                  .toFloat()
                  .unmask(1.0)
                  .rename('cost'))

    bands_to_export: List[ee.Image] = [total_cost]
    if include_slope:
        bands_to_export.append(slope_deg)
    if include_components:
        # Excess forest cost >= 0 (base 1.0 subtracted) so weights compose without double-counting
        forest_excess_cost = (forest_cost
                              .subtract(1.0)
                              .max(0.0)
                              .toFloat()
                              .unmask(0.0)
                              .rename('forest_cost'))
        bands_to_export.extend([
            forest_excess_cost,
            protected_cost.toFloat().unmask(0.0).rename('protected_cost'),
            water_cost.toFloat().unmask(0.0).rename('water_cost'),
        ])

    export_image = ee.Image.cat(bands_to_export) if len(bands_to_export) > 1 else total_cost

    return {
        'cost_image': export_image,
        'corridor_geometry': corridor,
        'bounds': corridor_info['bounds'],
        'crs': 'EPSG:4326',
        'transform': corridor_info['transform'],
        'scale': effective_scale,
        'requested_scale': routing_scale,
        'start': start,
        'end': end,
        'infrastructure_type': infrastructure_type,
        'buffer_km': effective_buffer_km,
        'includes_slope': include_slope,
        'includes_components': include_components
    }

