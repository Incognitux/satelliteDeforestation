"""
Ecological Cost Surface Module — Creates cost surfaces for least-cost path analysis.

This module provides functions to create ecological cost surfaces in GEE.
Cost surfaces represent the "ecological cost" of building infrastructure through each pixel.

MVP: Simple cost based on forest cover (Dynamic World).
Future: Add forest loss history, wildlife corridors, protected areas, slope, etc.

All functions run in Google Earth Engine (GEE).
"""

import ee
from typing import Optional, Dict, Any, List

# Import metrics functions
from metrics import get_dynamic_world_forest, get_annual_forest_loss


def create_forest_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    forest_cost: float = 10.0,
    non_forest_cost: float = 1.0
) -> ee.Image:
    """
    Create a cost surface based on forest cover.

    Args:
        year: Year for forest cover (default 2024)
        region: Region of interest (defaults to India)
        forest_cost: Cost value for forest pixels
        non_forest_cost: Cost value for non-forest pixels

    Returns:
        ee.Image with single band 'cost' representing ecological cost per pixel
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    forest = get_dynamic_world_forest(year, region)

    # Cost = forest_cost where forest, non_forest_cost elsewhere
    cost = forest.multiply(forest_cost - non_forest_cost).add(non_forest_cost).rename('cost')

    return cost


def create_loss_history_cost_surface(
    year_start: int = 2015,
    year_end: int = 2023,
    region: Optional[ee.Geometry] = None,
    loss_weight: float = 5.0
) -> ee.Image:
    """
    Create a cost surface based on historical forest loss.

    Areas with recent loss get higher cost (more ecologically sensitive).

    Args:
        year_start: Start year for loss history
        year_end: End year for loss history
        region: Region of interest
        loss_weight: Weight per year of loss detected

    Returns:
        ee.Image with single band 'loss_cost' representing loss-based cost
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    loss_layers = []
    for year in range(year_start, year_end + 1):
        loss = get_annual_forest_loss(year, region)
        loss_layers.append(loss)

    if not loss_layers:
        return ee.Image.constant(0).rename('loss_cost').clip(region)

    loss_history = ee.ImageCollection(loss_layers).sum().rename('loss_count')
    loss_cost = loss_history.multiply(loss_weight).rename('loss_cost')

    return loss_cost


def create_protected_areas_cost_surface(
    region: Optional[ee.Geometry] = None,
    protected_cost: float = 100.0
) -> ee.Image:
    """
    Create a cost surface based on protected areas.

    Args:
        region: Region of interest
        protected_cost: Cost value for protected area pixels

    Returns:
        ee.Image with single band 'protected_cost'
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    # WDPA (World Database on Protected Areas) - available in GEE
    # Note: This is a simplified version; real implementation would use WDPA
    wdpa = ee.FeatureCollection('WCMC/WDPA/current/polygons')

    # Filter to India
    india_protected = wdpa.filter(ee.Filter.eq('PARENT_ISO', 'IND'))

    # Rasterize protected areas
    protected_raster = india_protected.reduceToImage(
        properties=['WDPAID'],
        reducer=ee.Reducer.first()
    ).rename('protected')

    # Create cost: protected_cost inside PAs, 0 outside
    cost = protected_raster.gt(0).multiply(protected_cost).rename('protected_cost')

    return cost


def create_slope_cost_surface(
    region: Optional[ee.Geometry] = None,
    max_slope_cost: float = 10.0
) -> ee.Image:
    """
    Create a cost surface based on terrain slope.

    Steeper slopes = higher construction cost.

    Args:
        region: Region of interest
        max_slope_cost: Maximum additional cost for steep slopes

    Returns:
        ee.Image with single band 'slope_cost'
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    # SRTM DEM for slope calculation
    dem = ee.Image('USGS/SRTMGL1_003').clip(region)
    slope = ee.Terrain.slope(dem).rename('slope')  # Degrees

    # Normalize slope to 0-1 range (assuming max 45 degrees)
    slope_normalized = slope.divide(45).min(1)

    # Cost increases with slope
    slope_cost = slope_normalized.multiply(max_slope_cost).rename('slope_cost')

    return slope_cost


def create_composite_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    weights: Optional[Dict[str, float]] = None
) -> ee.Image:
    """
    Create a composite ecological cost surface combining multiple factors.

    Default weights (can be customized):
    - forest: 1.0 (base forest cover cost)
    - loss_history: 0.5 (historical loss)
    - protected: 2.0 (protected areas - high cost)
    - slope: 0.3 (terrain slope)

    Args:
        year: Base year for forest cover
        region: Region of interest
        weights: Dict of component weights

    Returns:
        ee.Image with single band 'composite_cost'
    """
    if region is None:
        region = ee.Geometry.Rectangle([68.0, 6.0, 98.0, 38.0])

    if weights is None:
        weights = {
            'forest': 1.0,
            'loss_history': 0.5,
            'protected': 2.0,
            'slope': 0.3
        }

    # Base cost (minimum 1)
    base_cost = ee.Image.constant(1.0)

    # Forest cost
    if weights.get('forest', 0) > 0:
        forest_cost = create_forest_cost_surface(year, region)
        base_cost = base_cost.add(forest_cost.subtract(1).multiply(weights['forest']))

    # Loss history cost
    if weights.get('loss_history', 0) > 0:
        loss_cost = create_loss_history_cost_surface(region=region)
        base_cost = base_cost.add(loss_cost.multiply(weights['loss_history']))

    # Protected areas cost
    if weights.get('protected', 0) > 0:
        protected_cost = create_protected_areas_cost_surface(region)
        base_cost = base_cost.add(protected_cost.multiply(weights['protected']))

    # Slope cost
    if weights.get('slope', 0) > 0:
        slope_cost = create_slope_cost_surface(region)
        base_cost = base_cost.add(slope_cost.multiply(weights['slope']))

    return base_cost.rename('composite_cost')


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
        Tile URL template string
    """
    if vis_params is None:
        vis_params = {
            'min': 1,
            'max': 50,
            'palette': ['#ffffb2', '#fecc5c', '#fd8d3c', '#f03b20', '#bd0026']
        }

    map_id = cost_image.getMapId(vis_params)
    return f"https://earthengine.googleapis.com/map/{map_id['mapid']}/{{z}}/{{x}}/{{y}}?token={map_id['token']}"


# Example usage and testing
if __name__ == '__main__':
    import os
    os.environ['EE_PROJECT'] = 'satellitedata-515017'
    ee.Initialize(project='satellitedata-515017')

    # Test cost surface creation
    region = ee.Geometry.Rectangle([75.0, 15.0, 76.0, 16.0])  # Western Ghats test area

    cost = create_forest_cost_surface(2024, region)
    print("Forest cost surface created")

    composite = create_composite_cost_surface(2024, region)
    print("Composite cost surface created")

    # Get tile URL
    url = get_cost_surface_tile_url(cost)
    print(f"Tile URL: {url}")