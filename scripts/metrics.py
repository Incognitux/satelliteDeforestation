"""
Forest Metrics Module — Reusable GEE functions for computing forest metrics.

This module provides functions to compute forest area, cover percentage,
annual loss, and trend data for any geometry and year range.

All functions run in Google Earth Engine (GEE) — no local raster processing.
"""

import ee
from typing import Dict, Any, List, Optional

# Dynamic World forest class
DW_FOREST_CLASS = 1  # "trees" class


def get_dynamic_world_forest(year: int, region: Optional[ee.Geometry] = None) -> ee.Image:
    """
    Get forest cover mask from Dynamic World for a given year.

    Args:
        year: Year to get forest cover for (e.g., 2024)
        region: Optional region to filter bounds (defaults to India)

    Returns:
        ee.Image with single band 'forest_{year}' (1 = forest, 0 = non-forest)
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])  # India bounds

    start = f"{year}-01-01"
    end = f"{year}-12-31"

    dw = (ee.ImageCollection('GOOGLE/DYNAMICWORLD/V1')
          .filterBounds(region)
          .filterDate(start, end)
          .mode())  # Most frequent class per pixel

    # Class 1 = trees (forest)
    forest = dw.select('label').eq(DW_FOREST_CLASS).rename(f'forest_{year}')
    return forest


def get_annual_forest_loss(year: int, region: Optional[ee.Geometry] = None) -> ee.Image:
    """
    Detect forest loss between year and year+1 using Dynamic World.

    Loss = forest in year AND non-forest in year+1.

    Args:
        year: Base year (loss detected between year and year+1)
        region: Optional region to filter bounds

    Returns:
        ee.Image with single band 'loss_{year}' (1 = loss, 0 = no loss)
    """
    forest_t = get_dynamic_world_forest(year, region)
    forest_t1 = get_dynamic_world_forest(year + 1, region)

    loss = forest_t.And(forest_t1.Not()).rename(f'loss_{year}')
    return loss


def compute_forest_area_ha(image: ee.Image, geometry: ee.Geometry, scale: int = 10) -> float:
    """
    Compute forest area in hectares from a binary forest mask.

    Args:
        image: Binary forest mask (1 = forest)
        geometry: Region to compute area for
        scale: Resolution in meters (Dynamic World = 10m)

    Returns:
        Forest area in hectares
    """
    area_img = image.multiply(ee.Image.pixelArea()).divide(10000)  # m² to ha

    stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=geometry,
        scale=scale,
        maxPixels=1e9,
        bestEffort=True
    ).getInfo()

    # Get the first (and only) band value
    for key, value in stats.items():
        return value if value is not None else 0.0
    return 0.0


def compute_total_area_ha(geometry: ee.Geometry, scale: int = 10) -> float:
    """
    Compute total area of a geometry in hectares.

    Args:
        geometry: Region to compute area for
        scale: Resolution in meters

    Returns:
        Total area in hectares
    """
    area_img = ee.Image.pixelArea().divide(10000)

    stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=geometry,
        scale=scale,
        maxPixels=1e9,
        bestEffort=True
    ).getInfo()

    for key, value in stats.items():
        return value if value is not None else 1.0
    return 1.0


def compute_total_area_ha_fast(geometry: ee.Geometry) -> float:
    """
    Fast area computation using geodesic area (no raster reduction).
    """
    area_m2 = geometry.area().getInfo()
    return area_m2 / 10000


def compute_metrics_for_geometry(
    geometry: Dict[str, Any],
    year_start: int = 2015,
    year_end: int = 2024,
    region: Optional[ee.Geometry] = None
) -> Dict[str, Any]:
    """
    Compute forest metrics for a given geometry and year range.

    This is the main entry point used by the web API.

    Args:
        geometry: GeoJSON geometry dict
        year_start: Start year (inclusive)
        year_end: End year (inclusive)
        region: Optional GEE region for bounding (defaults to India)

    Returns:
        Dict with:
        - forestAreaHa: Forest area in end year
        - forestCoverPct: Forest cover % in end year
        - annualLossHa: Average annual forest loss (ha/yr)
        - netChangeHa: Net change in forest area over period
        - trendData: List of {year, forestAreaHa, forestCoverPct} per year
    """
    ee_geom = ee.Geometry(geometry)

    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    # Validate within bounds
    bounds = ee_geom.bounds().getInfo()
    coords = bounds['coordinates'][0]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    india_bounds = [68.0, 6.0, 98.0, 38.0]
    if min(lons) < india_bounds[0] or max(lons) > india_bounds[2] or \
       min(lats) < india_bounds[1] or max(lats) > india_bounds[3]:
        raise ValueError("Geometry must be within India bounds")

    # Adaptive scale: use coarser resolution for larger areas to avoid timeout
    # Calculate approximate area in km²
    area_km2 = ee_geom.area().divide(1e6).getInfo()
    if area_km2 > 50000:  # > 50,000 km² (large state)
        scale = 100  # 100m
    elif area_km2 > 5000:  # > 5,000 km²
        scale = 30   # 30m
    else:
        scale = 10   # 10m (native Dynamic World)

    # Batch compute forest for all years
    forest_bands = []
    for year in range(year_start, year_end + 1):
        forest_bands.append(get_dynamic_world_forest(year, region))

    multi_forest = ee.Image.cat(forest_bands)
    area_img = multi_forest.multiply(ee.Image.pixelArea()).divide(10000)

    area_stats = area_img.reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=ee_geom,
        scale=scale,
        maxPixels=1e9,
        bestEffort=True
    ).getInfo()

    # Total area - use fast geodesic computation (no raster)
    total_area_ha = compute_total_area_ha_fast(ee_geom)

    # Build trend data
    trend_data = []
    for year in range(year_start, year_end + 1):
        forest_area_ha = area_stats.get(f'forest_{year}', 0)
        cover_pct = (forest_area_ha / total_area_ha * 100) if total_area_ha > 0 else 0
        trend_data.append({
            'year': year,
            'forestAreaHa': round(forest_area_ha, 2),
            'forestCoverPct': round(cover_pct, 2)
        })

    # Batch compute annual loss (use adaptive scale)
    loss_bands = []
    for year in range(year_start, year_end):
        loss_bands.append(get_annual_forest_loss(year, region))

    if loss_bands:
        multi_loss = ee.Image.cat(loss_bands)
        loss_area_img = multi_loss.multiply(ee.Image.pixelArea()).divide(10000)
        loss_stats = loss_area_img.reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=ee_geom,
            scale=scale,
            maxPixels=1e9,
            bestEffort=True
        ).getInfo()

        loss_areas = [loss_stats.get(f'loss_{year}', 0) for year in range(year_start, year_end)]
        avg_annual_loss = sum(loss_areas) / len(loss_areas) if loss_areas else 0
    else:
        avg_annual_loss = 0

    net_change = trend_data[-1]['forestAreaHa'] - trend_data[0]['forestAreaHa'] if len(trend_data) >= 2 else 0

    return {
        'forestAreaHa': trend_data[-1]['forestAreaHa'] if trend_data else 0,
        'forestCoverPct': trend_data[-1]['forestCoverPct'] if trend_data else 0,
        'annualLossHa': round(avg_annual_loss, 2),
        'netChangeHa': round(net_change, 2),
        'trendData': trend_data,
        'scaleUsed': scale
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
        line_coords: List of [lon, lat] coordinates defining the line
        corridor_width_m: Buffer width in meters (default 1km)
        year: Year for forest cover (default 2024)
        region: Optional GEE region for bounding

    Returns:
        Forest area in hectares within the corridor
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    line = ee.Geometry.LineString(line_coords)
    corridor = line.buffer(corridor_width_m)

    forest = get_dynamic_world_forest(year, region)
    forest_area = forest.multiply(ee.Image.pixelArea()).divide(10000).reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=corridor,
        scale=10,
        maxPixels=1e9,
        bestEffort=True
    ).getInfo()

    for key, value in forest_area.items():
        return value if value is not None else 0.0
    return 0.0


# Convenience function for batch corridor analysis
def compute_forest_for_corridors(
    corridors: List[Dict[str, Any]],
    year: int = 2024,
    region: Optional[ee.Geometry] = None
) -> Dict[str, float]:
    """
    Compute forest area for multiple corridors in a single GEE call.

    Args:
        corridors: List of {id: str, geometry: GeoJSON} dicts
        year: Year for forest cover
        region: Optional GEE region for bounding

    Returns:
        Dict mapping corridor id to forest area (ha)
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    features = []
    for corridor in corridors:
        geom = ee.Geometry(corridor['geometry'])
        features.append(ee.Feature(geom, {'corridor_id': corridor['id']}))

    fc = ee.FeatureCollection(features)
    forest = get_dynamic_world_forest(year, region)

    stats = forest.multiply(ee.Image.pixelArea()).divide(10000).reduceRegions(
        collection=fc,
        reducer=ee.Reducer.sum(),
        scale=10
    ).getInfo()

    results = {}
    for feat in stats['features']:
        cid = feat['properties'].get('corridor_id')
        val = feat['properties'].get('forest_' + str(year), 0)
        results[cid] = val if val is not None else 0.0

    return results