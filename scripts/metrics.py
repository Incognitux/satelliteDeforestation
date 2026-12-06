"""
Forest Metrics Module — Reusable GEE functions for computing forest metrics (Dynamic World legacy).

This module provides functions to compute forest area, cover percentage,
annual loss, and trend data for any geometry and year range using Google
Dynamic World V1 (10m). For new pipelines, prefer `scripts/metrics_hansen.py`.

Runs in: GEE
    All imagery filtering, band math, and area reductions execute server-side in
    Google Earth Engine (GEE). Only small reduced summary dicts/floats are
    transferred locally.
"""

import ee
from typing import Dict, Any, List, Optional, cast

# Pinned dataset and bounds constants
DYNAMIC_WORLD_COLLECTION = 'GOOGLE/DYNAMICWORLD/V1'
DW_FOREST_CLASS = 1  # "trees" class
DW_MIN_YEAR = 2015
DW_MAX_YEAR = 2025
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]


def _clamp_year(year: int) -> int:
    """Clamp year to valid Dynamic World range to prevent unbounded GEE queries."""
    return max(DW_MIN_YEAR, min(int(year), DW_MAX_YEAR))


def _validate_coords_in_india(coords: List[List[float]]) -> None:
    """Validate that a list of [lon, lat] coordinates falls within India bounds."""
    for i, coord in enumerate(coords):
        lon, lat = coord[0], coord[1]
        if (lon < INDIA_BOUNDS[0] or lon > INDIA_BOUNDS[2] or
                lat < INDIA_BOUNDS[1] or lat > INDIA_BOUNDS[3]):
            raise ValueError(f"Coordinate {i} ({lon}, {lat}) is outside India bounds")


def get_dynamic_world_forest(year: int, region: Optional[ee.Geometry] = None) -> ee.Image:
    """
    Get forest cover mask from Dynamic World for a given year.

    Args:
        year: Year to get forest cover for (clamped to 2015-2025)
        region: Optional region to filter bounds (defaults to India)

    Returns:
        ee.Image with single band 'forest_{year}' (1 = forest, 0 = non-forest)
    """
    year = _clamp_year(year)
    if region is None:
        region = cast(ee.Geometry, ee.Geometry.Rectangle(INDIA_BOUNDS))

    start = f"{year}-01-01"
    end = f"{year}-12-31"

    dw = (ee.ImageCollection(DYNAMIC_WORLD_COLLECTION)
          .filterBounds(region)
          .filterDate(start, end)
          .mode())  # Most frequent class per pixel

    # Class 1 = trees (forest)
    forest = dw.select('label').eq(DW_FOREST_CLASS).rename(f'forest_{year}')
    return cast(ee.Image, forest)


def get_annual_forest_loss(year: int, region: Optional[ee.Geometry] = None) -> ee.Image:
    """
    Detect forest loss between year and year+1 using Dynamic World.

    Loss = forest in year AND non-forest in year+1.

    Args:
        year: Base year (loss detected between year and year+1, clamped to 2015-2024)
        region: Optional region to filter bounds

    Returns:
        ee.Image with single band 'loss_{year}' (1 = loss, 0 = no loss)
    """
    year = max(DW_MIN_YEAR, min(int(year), DW_MAX_YEAR - 1))
    forest_t = get_dynamic_world_forest(year, region)
    forest_t1 = get_dynamic_world_forest(year + 1, region)

    loss = forest_t.And(forest_t1.Not()).rename(f'loss_{year}')
    return cast(ee.Image, loss)


def compute_total_area_ha_fast(geometry: ee.Geometry) -> float:
    """
    Fast area computation using WGS84 geodesic area (no raster reduction).
    """
    area_m2 = geometry.area().getInfo()
    return float(area_m2 or 0.0) / 10000.0


def compute_metrics_for_geometry(
    geometry: Any,
    year_start: int = 2015,
    year_end: int = 2024,
    region: Optional[ee.Geometry] = None
) -> Dict[str, Any]:
    """
    Compute forest metrics for a given geometry and year range.

    This is the legacy Dynamic World entry point kept for backward compatibility.

    Args:
        geometry: GeoJSON geometry dict or ee.Geometry
        year_start: Start year (inclusive, clamped to 2015-2025)
        year_end: End year (inclusive, clamped to 2015-2025)
        region: Optional GEE region for bounding (defaults to India)

    Returns:
        Dict with forestAreaHa, forestCoverPct, annualLossHa, netChangeHa,
        trendData, scaleUsed, and area metadata
    """
    ee_geom = geometry if isinstance(geometry, ee.Geometry) else ee.Geometry(geometry)

    if region is None:
        region = cast(ee.Geometry, ee.Geometry.Rectangle(INDIA_BOUNDS))

    # Clamp years to valid Dynamic World range to avoid unbounded GEE requests
    year_start = _clamp_year(year_start)
    year_end = _clamp_year(year_end)
    if year_start > year_end:
        raise ValueError(f"year_start ({year_start}) must be <= year_end ({year_end})")

    # Validate within bounds and compute geodesic total area in one GEE call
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

    area_m2 = float(geom_meta.get('area_m2') or 0.0)
    total_area_ha = area_m2 / 10000.0
    area_km2 = area_m2 / 1e6

    # Adaptive scale: use coarser resolution for larger areas to avoid timeout
    if area_km2 > 50000:  # > 50,000 km² (large state)
        scale = 100  # 100m
    elif area_km2 > 5000:  # > 5,000 km²
        scale = 30   # 30m
    else:
        scale = 10   # 10m (native Dynamic World)

    # Batch compute forest for all years
    forest_bands = [
        get_dynamic_world_forest(year, region)
        for year in range(year_start, year_end + 1)
    ]

    multi_forest = ee.Image.cat(forest_bands)
    area_img = multi_forest.multiply(ee.Image.pixelArea()).divide(10000)

    area_stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=ee_geom,
        scale=scale,
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    # Build trend data
    trend_data = []
    for year in range(year_start, year_end + 1):
        forest_area_ha = float(area_stats.get(f'forest_{year}') or 0.0)
        cover_pct = (forest_area_ha / total_area_ha * 100.0) if total_area_ha > 0 else 0.0
        trend_data.append({
            'year': year,
            'forestAreaHa': round(forest_area_ha, 2),
            'forestCoverPct': round(cover_pct, 2)
        })

    # Batch compute annual loss (use adaptive scale)
    loss_bands = [
        get_annual_forest_loss(year, region)
        for year in range(year_start, year_end)
    ]

    if loss_bands:
        multi_loss = ee.Image.cat(loss_bands)
        loss_area_img = multi_loss.multiply(ee.Image.pixelArea()).divide(10000)
        loss_stats = loss_area_img.reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=ee_geom,
            scale=scale,
            maxPixels=1_000_000_000,
            bestEffort=True
        ).getInfo() or {}

        loss_areas = [float(loss_stats.get(f'loss_{year}') or 0.0) for year in range(year_start, year_end)]
        avg_annual_loss = sum(loss_areas) / len(loss_areas) if loss_areas else 0.0
    else:
        avg_annual_loss = 0.0

    net_change = trend_data[-1]['forestAreaHa'] - trend_data[0]['forestAreaHa'] if len(trend_data) >= 2 else 0.0

    return {
        'forestAreaHa': trend_data[-1]['forestAreaHa'] if trend_data else 0.0,
        'forestCoverPct': trend_data[-1]['forestCoverPct'] if trend_data else 0.0,
        'annualLossHa': round(avg_annual_loss, 2),
        'netChangeHa': round(net_change, 2),
        'trendData': trend_data,
        'scaleUsed': scale,
        'methodology': {
            'dataset': DYNAMIC_WORLD_COLLECTION,
            'resolution': f'{scale}m',
            'crs': 'EPSG:4326 (areas via WGS84 ellipsoidal pixelArea)',
            'areaUnit': 'ha'
        }
    }


def compute_forest_crossed_by_line(
    line_coords: List[List[float]],
    corridor_width_m: float = 1000,
    year: int = 2024,
    region: Optional[ee.Geometry] = None
) -> float:
    """
    Compute forest area (ha) crossed by a line with a buffer corridor.

    Used for route impact assessment.

    Args:
        line_coords: List of [lon, lat] coordinates defining the line (within India)
        corridor_width_m: Buffer width in meters (default 1km)
        year: Year for forest cover (clamped to 2015-2025)
        region: Optional GEE region for bounding

    Returns:
        Forest area in hectares within the corridor
    """
    _validate_coords_in_india(line_coords)
    year = _clamp_year(year)

    if region is None:
        region = cast(ee.Geometry, ee.Geometry.Rectangle(INDIA_BOUNDS))

    line = ee.Geometry.LineString(line_coords)
    corridor = line.buffer(corridor_width_m)

    forest = get_dynamic_world_forest(year, region)
    forest_area = forest.multiply(ee.Image.pixelArea()).divide(10000).reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=corridor,
        scale=10,
        maxPixels=1_000_000_000,
        bestEffort=True
    ).getInfo() or {}

    for _, value in forest_area.items():
        return float(value) if value is not None else 0.0
    return 0.0
