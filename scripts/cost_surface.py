"""
Ecological Cost Surface Module — Creates cost surfaces for least-cost path analysis.

This module provides functions to construct ecological cost surfaces representing
the relative environmental and terrain cost of infrastructure construction per pixel,
combining forest cover, historical loss, WDPA protected areas, JRC surface water,
and SRTM terrain slope.

Runs in: GEE
    All raster algebra, WDPA rasterization, terrain slope derivation, and tile URL
    generation run server-side in Google Earth Engine (GEE).
"""

import os
import re
import ee
from typing import Optional, Dict, Any, cast

from metrics import get_dynamic_world_forest, get_annual_forest_loss
from metrics_hansen import (
    SRTM_DEM,
    WDPA_COLLECTION,
    JRC_WATER,
    DEFAULT_TREE_COVER_THRESHOLD,
    get_forest_mask_year,
    get_hansen_image,
    get_india_geometry,
)


def create_forest_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    forest_cost: float = 10.0,
    non_forest_cost: float = 1.0,
    use_hansen: bool = True,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD
) -> ee.Image:
    """
    Create a cost surface based on forest cover (Hansen GFC by default, or Dynamic World).

    Args:
        year: Year for forest cover (default 2024; 2000-2024 for Hansen)
        region: Region of interest (defaults to India)
        forest_cost: Cost value for forest pixels
        non_forest_cost: Cost value for non-forest pixels
        use_hansen: Use Hansen GFC (30m) when True, Dynamic World (10m) when False
        tree_cover_threshold: Tree canopy % threshold when `use_hansen=True`

    Returns:
        ee.Image with single band 'cost' representing ecological cost per pixel
    """
    if region is None:
        region = get_india_geometry()

    if use_hansen:
        forest = get_forest_mask_year(year, region, tree_cover_threshold).unmask(0)
    else:
        forest = get_dynamic_world_forest(year, region).unmask(0)

    # Cost = forest_cost where forest, non_forest_cost elsewhere
    cost = forest.multiply(forest_cost - non_forest_cost).add(non_forest_cost).rename('cost')
    return cast(ee.Image, cost)


def create_loss_history_cost_surface(
    year_start: int = 2015,
    year_end: int = 2023,
    region: Optional[ee.Geometry] = None,
    loss_weight: float = 5.0,
    use_hansen: bool = True
) -> ee.Image:
    """
    Create a cost surface based on historical forest loss.

    Areas with recent loss get higher cost (more ecologically sensitive).

    Args:
        year_start: Start year for loss history
        year_end: End year for loss history
        region: Region of interest
        loss_weight: Weight applied to detected historical loss
        use_hansen: Use Hansen lossyear when True, Dynamic World when False

    Returns:
        ee.Image with single band 'loss_cost' representing loss-based cost
    """
    if region is None:
        region = get_india_geometry()

    if year_start > year_end:
        return cast(ee.Image, ee.Image.constant(0).rename('loss_cost').clip(region))

    if use_hansen:
        y0 = max(2001, min(int(year_start), 2024)) - 2000
        y1 = max(2001, min(int(year_end), 2024)) - 2000
        lossyear = get_hansen_image(region).select('lossyear')
        recent_loss = lossyear.gte(y0).And(lossyear.lte(y1)).unmask(0)
        return cast(ee.Image, recent_loss.multiply(loss_weight).rename('loss_cost'))

    loss_layers = [
        get_annual_forest_loss(year, region).unmask(0)
        for year in range(year_start, year_end + 1)
    ]

    if not loss_layers:
        return cast(ee.Image, ee.Image.constant(0).rename('loss_cost').clip(region))

    loss_history = ee.ImageCollection(loss_layers).sum().rename('loss_count')
    return cast(ee.Image, loss_history.multiply(loss_weight).rename('loss_cost'))


def create_protected_areas_cost_surface(
    region: Optional[ee.Geometry] = None,
    protected_cost: float = 100.0
) -> ee.Image:
    """
    Create a cost surface based on WDPA protected areas.

    Args:
        region: Region of interest
        protected_cost: Cost value inside protected areas (0 outside)

    Returns:
        ee.Image with single band 'protected_cost'
    """
    if region is None:
        region = get_india_geometry()

    wdpa = (
        ee.FeatureCollection(WDPA_COLLECTION)
        .filter(ee.Filter.eq('PARENT_ISO', 'IND'))
        .filterBounds(region)
    )
    protected_raster = (wdpa.reduceToImage(
        properties=['WDPAID'],
        reducer=ee.Reducer.first()
    ).gt(0).unmask(0))

    return cast(ee.Image, protected_raster.multiply(protected_cost).rename('protected_cost'))


def create_water_cost_surface(
    region: Optional[ee.Geometry] = None,
    water_cost: float = 80.0,
    min_occurrence: int = 20
) -> ee.Image:
    """
    Create a cost surface penalizing river and surface water crossings (JRC GSW).

    Args:
        region: Region of interest
        water_cost: Maximum cost at 100% water occurrence
        min_occurrence: Minimum occurrence % (0-100) to penalize

    Returns:
        ee.Image with single band 'water_cost'
    """
    if region is None:
        region = get_india_geometry()

    occ = ee.Image(JRC_WATER).select('occurrence').clip(region).unmask(0)
    occ_filtered = occ.where(occ.lt(min_occurrence), 0)
    return cast(ee.Image, occ_filtered.divide(100.0).multiply(water_cost).rename('water_cost'))


def create_slope_cost_surface(
    region: Optional[ee.Geometry] = None,
    max_slope_cost: float = 10.0
) -> ee.Image:
    """
    Create a cost surface based on SRTM terrain slope.

    Steeper slopes = higher construction cost.

    Args:
        region: Region of interest
        max_slope_cost: Maximum additional cost at >= 45 degree slopes

    Returns:
        ee.Image with single band 'slope_cost'
    """
    if region is None:
        region = get_india_geometry()

    dem = ee.Image(SRTM_DEM).clip(region)
    slope = ee.Terrain.slope(dem).unmask(0).rename('slope')  # Degrees
    slope_normalized = slope.divide(45).min(1)
    return cast(ee.Image, slope_normalized.multiply(max_slope_cost).rename('slope_cost'))


def create_terrain_baseline_cost_surface(
    region: Optional[ee.Geometry] = None,
    slope_weight: float = 0.5,
    max_slope_cost: float = 10.0
) -> ee.Image:
    """
    Create a terrain-only baseline cost surface (B1: Fastest preset, ignores ecology).

    Computes `1.0 + slope_weight * slope_cost` everywhere using SRTM terrain slope,
    excluding forest cover, protected areas, and water penalties.

    Args:
        region: Region of interest (defaults to India)
        slope_weight: Weight multiplier applied to slope cost
        max_slope_cost: Maximum additional cost at >= 45 degree slopes

    Returns:
        ee.Image with single band 'cost'
    """
    if region is None:
        region = get_india_geometry()

    slope_cost = create_slope_cost_surface(region=region, max_slope_cost=max_slope_cost)
    baseline = ee.Image.constant(1.0).add(slope_cost.multiply(slope_weight)).rename('cost')
    return cast(ee.Image, baseline)


def create_composite_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    weights: Optional[Dict[str, float]] = None,
    use_hansen: bool = True
) -> ee.Image:
    """
    Create a composite ecological cost surface combining multiple factors.

    Default weights:
    - forest: 1.0 (base forest cover cost)
    - loss_history: 0.5 (historical loss)
    - protected: 2.0 (WDPA protected areas - high cost)
    - water: 0.5 (JRC surface water / river crossings)
    - slope: 0.3 (SRTM terrain slope)

    Args:
        year: Base year for forest cover
        region: Region of interest
        weights: Dict of component weights
        use_hansen: Use Hansen GFC when True, Dynamic World when False

    Returns:
        ee.Image with single band 'composite_cost'
    """
    if region is None:
        region = get_india_geometry()

    if weights is None:
        weights = {
            'forest': 1.0,
            'loss_history': 0.5,
            'protected': 2.0,
            'water': 0.5,
            'slope': 0.3
        }

    # Base cost (minimum 1)
    base_cost = ee.Image.constant(1.0)

    if weights.get('forest', 0) > 0:
        forest_cost = create_forest_cost_surface(year, region, use_hansen=use_hansen)
        base_cost = base_cost.add(forest_cost.subtract(1).multiply(weights['forest']))

    if weights.get('loss_history', 0) > 0:
        loss_cost = create_loss_history_cost_surface(region=region, use_hansen=use_hansen)
        base_cost = base_cost.add(loss_cost.multiply(weights['loss_history']))

    if weights.get('protected', 0) > 0:
        protected_cost = create_protected_areas_cost_surface(region)
        base_cost = base_cost.add(protected_cost.multiply(weights['protected']))

    if weights.get('water', 0) > 0:
        water_cost = create_water_cost_surface(region)
        base_cost = base_cost.add(water_cost.multiply(weights['water']))

    if weights.get('slope', 0) > 0:
        slope_cost = create_slope_cost_surface(region)
        base_cost = base_cost.add(slope_cost.multiply(weights['slope']))

    return cast(ee.Image, base_cost.rename('composite_cost'))


def get_cost_surface_tile_url(
    cost_image: ee.Image,
    vis_params: Optional[Dict[str, Any]] = None
) -> str:
    """
    Get a tile URL for visualizing a cost surface.

    Args:
        cost_image: ee.Image with cost surface
        vis_params: Visualization parameters

    Returns:
        Tile URL template string (contains an access token; never log the raw URL).
    """
    if vis_params is None:
        vis_params = {
            'min': 1,
            'max': 50,
            'palette': ['#ffffb2', '#fecc5c', '#fd8d3c', '#f03b20', '#bd0026']
        }

    map_id = cost_image.getMapId(vis_params)
    return f"https://earthengine.googleapis.com/map/{map_id['mapid']}/{{z}}/{{x}}/{{y}}?token={map_id['token']}"


if __name__ == '__main__':
    ee_project = os.environ.get('EE_PROJECT')
    if not ee_project:
        raise ValueError("EE_PROJECT environment variable is required to initialize Earth Engine")
    ee.Initialize(project=ee_project)

    region = ee.Geometry.Rectangle([75.0, 15.0, 76.0, 16.0])  # Example test bounding box

    cost = create_forest_cost_surface(2024, region)
    print("Forest cost surface created")

    composite = create_composite_cost_surface(2024, region)
    print("Composite cost surface created")

    url = get_cost_surface_tile_url(cost)
    redacted_url = re.sub(r'([?&]token=)[^&]+', r'\1<REDACTED>', url)
    print(f"Tile URL: {redacted_url}")

