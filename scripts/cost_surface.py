"""
Ecological Cost Surface Module — Creates cost surfaces for least-cost path analysis.

This module provides functions to create ecological cost surfaces in GEE.
Cost surfaces represent the "ecological cost" of building infrastructure through each pixel.

Features:
- Forest cover (Hansen GFC)
- Historical forest loss
- Protected areas (WDPA) — hard barriers or high cost
- Wildlife corridors / KBAs / priority conservation areas
- Terrain slope
- Infrastructure-specific weights (road vs rail)

All functions run in Google Earth Engine (GEE).
"""

import ee
from typing import Optional, Dict, Any, List, Union

# Import metrics functions
from metrics_hansen import get_forest_mask_year, get_india_geometry


def create_forest_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    forest_cost: float = 10.0,
    non_forest_cost: float = 1.0,
    tree_cover_threshold: int = 30
) -> ee.Image:
    """
    Create a cost surface based on forest cover (Hansen GFC).

    Args:
        year: Year for forest cover (default 2024, range 2000-2024)
        region: Region of interest (defaults to India)
        forest_cost: Cost value for forest pixels
        non_forest_cost: Cost value for non-forest pixels
        tree_cover_threshold: % tree cover in 2000 to define forest

    Returns:
        ee.Image with single band 'cost' representing ecological cost per pixel
    """
    if region is None:
        region = get_india_geometry()

    forest = get_forest_mask_year(year, region, tree_cover_threshold=tree_cover_threshold)

    # Cost = forest_cost where forest, non_forest_cost elsewhere
    cost = forest.multiply(forest_cost - non_forest_cost).add(non_forest_cost).rename('cost')

    return cost


def create_loss_history_cost_surface(
    year_start: int = 2001,
    year_end: int = 2024,
    region: Optional[ee.Geometry] = None,
    loss_weight: float = 5.0,
    tree_cover_threshold: int = 30,
    min_mapping_unit_ha: float = 0.5,
    persistence_years: int = 2
) -> ee.Image:
    """
    Create a cost surface based on historical forest loss (Hansen GFC).

    Areas with recent loss get higher cost (more ecologically sensitive).

    Args:
        year_start: Start year for loss history (2001-2024)
        year_end: End year for loss history (2001-2024)
        region: Region of interest
        loss_weight: Weight per year of loss detected
        tree_cover_threshold: % tree cover in 2000 to define forest
        min_mapping_unit_ha: Minimum patch size for loss detection
        persistence_years: Loss confirmation period

    Returns:
        ee.Image with single band 'loss_cost' representing loss-based cost
    """
    if region is None:
        region = get_india_geometry()

    from metrics_hansen import get_annual_loss_mask

    loss_layers = []
    for year in range(year_start, year_end + 1):
        loss = get_annual_loss_mask(
            year, region,
            tree_cover_threshold=tree_cover_threshold,
            min_mapping_unit_ha=min_mapping_unit_ha,
            persistence_years=persistence_years
        )
        loss_layers.append(loss)

    if not loss_layers:
        return ee.Image.constant(0).rename('loss_cost').clip(region)

    loss_history = ee.ImageCollection(loss_layers).sum().rename('loss_count')
    loss_cost = loss_history.multiply(loss_weight).rename('loss_cost')

    return loss_cost


def create_protected_areas_cost_surface(
    region: Optional[ee.Geometry] = None,
    protected_cost: float = 1000.0,
    as_barrier: bool = True
) -> ee.Image:
    """
    Create a cost surface based on protected areas (WDPA).

    Args:
        region: Region of interest
        protected_cost: Cost value for protected area pixels (very high = barrier)
        as_barrier: If True, creates a mask (1 inside PA, 0 outside) for use as hard barrier

    Returns:
        ee.Image with single band 'protected_cost' or 'protected_mask'
    """
    if region is None:
        region = get_india_geometry()

    # WDPA (World Database on Protected Areas) - available in GEE
    wdpa = ee.FeatureCollection('WCMC/WDPA/current/polygons')

    # Filter to India
    india_protected = wdpa.filter(ee.Filter.eq('PARENT_ISO', 'IND'))

    # Rasterize protected areas
    protected_raster = india_protected.reduceToImage(
        properties=['WDPAID'],
        reducer=ee.Reducer.first()
    ).rename('protected')

    if as_barrier:
        # Return binary mask (1 = protected, 0 = not protected) for use as hard barrier
        mask = protected_raster.gt(0).rename('protected_mask')
        return mask
    else:
        # Return cost surface (high cost inside PAs)
        cost = protected_raster.gt(0).multiply(protected_cost).rename('protected_cost')
        return cost


def create_protected_areas_mask(
    region: Optional[ee.Geometry] = None
) -> ee.Image:
    """
    Create a binary mask of protected areas (1 = protected, 0 = not protected).
    Use as hard barrier in routing (impassable).

    Args:
        region: Region of interest

    Returns:
        ee.Image with single band 'protected_mask' (0 or 1)
    """
    return create_protected_areas_cost_surface(region, as_barrier=True)


def create_wildlife_corridors_cost_surface(
    region: Optional[ee.Geometry] = None,
    corridor_cost: float = 500.0,
    include_kbas: bool = True,
    include_ecoregions: bool = True,
    include_tiger_elephant_corridors: bool = True
) -> ee.Image:
    """
    Create a cost surface based on wildlife corridors and priority conservation areas.

    Data sources in GEE:
    - Key Biodiversity Areas (KBAs): Not directly in GEE, but can use WDPA with IUCN categories
    - Ecoregions: RESOLVE Ecoregions 2017 (846 global ecoregions)
    - Tiger/Elephant corridors: Not directly in GEE, approximate via priority areas

    For MVP, we use:
    1. RESOLVE Ecoregions (high biodiversity ecoregions in India)
    2. WDPA Category Ia/Ib/II (strict nature reserves, wilderness, national parks)
    3. Forest patches > 1000 ha (large contiguous forest = potential corridors)

    Args:
        region: Region of interest
        corridor_cost: Cost value for corridor pixels
        include_kbas: Include Key Biodiversity Areas approximation
        include_ecoregions: Include high-priority ecoregions
        include_tiger_elephant_corridors: Include large forest patches as corridor proxies

    Returns:
        ee.Image with single band 'corridor_cost' representing corridor cost
    """
    if region is None:
        region = get_india_geometry()

    corridor_layers = []

    # 1. RESOLVE Ecoregions 2017 - filter to high-priority Indian ecoregions
    if include_ecoregions:
        # RESOLVE Ecoregions in GEE: 'RESOLVE/Ecoregions/2017'
        # High-priority Indian ecoregions (Western Ghats, Eastern Himalayas, etc.)
        ecoregions = ee.FeatureCollection('RESOLVE/Ecoregions/2017')
        # Filter to India-relevant ecoregions
        # Ecoregion names for India: Western Ghats, Eastern Himalayas, Sundarbans, etc.
        priority_ecoregions = ecoregions.filter(
            ee.Filter.inList('ECO_NAME', [
                'Western Ghats',
                'Eastern Himalayan Broadleaf Forests',
                'Eastern Himalayan Subalpine Conifer Forests',
                'Brahmaputra Valley Semi-Evergreen Forests',
                'Sundarbans Mangroves',
                'Central Indian and Deccan Plateau Forests',
                'North Western Ghats Montane Rain Forests',
                'South Western Ghats Montane Rain Forests',
                'South Deccan Plateau Dry Deciduous Forests',
                'Central Deccan Plateau Dry Deciduous Forests',
                'Eastern Highlands Moist Deciduous Forests',
                'Chota-Nagpur Dry Deciduous Forests',
                'Terai-Duar Savanna and Grasslands',
                'Himalayan Subtropical Broadleaf Forests',
                'Himalayan Subtropical Pine Forests',
                'Western Himalayan Broadleaf Forests',
                'Western Himalayan Subalpine Conifer Forests'
            ])
        )
        if priority_ecoregions.size().getInfo() > 0:
            eco_raster = priority_ecoregions.reduceToImage(
                properties=['ECO_ID'], reducer=ee.Reducer.first()
            ).rename('ecoregion')
            corridor_layers.append(eco_raster.gt(0))

    # 2. WDPA Strict Protection Categories (Ia, Ib, II) as corridor cores
    if include_kbas:
        wdpa = ee.FeatureCollection('WCMC/WDPA/current/polygons')
        strict_pas = wdpa.filter(
            ee.Filter.And(
                ee.Filter.eq('PARENT_ISO', 'IND'),
                ee.Filter.inList('IUCN_CAT', ['Ia', 'Ib', 'II'])
            )
        )
        if strict_pas.size().getInfo() > 0:
            strict_raster = strict_pas.reduceToImage(
                properties=['WDPAID'], reducer=ee.Reducer.first()
            ).rename('strict_pa')
            corridor_layers.append(strict_raster.gt(0))

    # 3. Large forest patches (>1000 ha) as corridor proxies
    if include_tiger_elephant_corridors:
        # Use Hansen forest cover 2024 to find large patches
        forest_2024 = get_forest_mask_year(2024, region, tree_cover_threshold=30)
        # Connected components to find patches
        cc = forest_2024.connectedComponents(**{
            'connectedness': ee.Kernel.square(1),
            'maxSize': 1024
        })
        patch_area = cc.select('labels').connectedPixelCount(1024, False)
        # 30m pixel = 0.09 ha, so 1000 ha = ~11111 pixels
        large_patches = patch_area.gte(11111)
        # Dilate slightly to create buffer around cores
        large_patches = large_patches.focal_max(1000, 'circle', 'meters')
        corridor_layers.append(large_patches.rename('large_forest'))

    if not corridor_layers:
        return ee.Image.constant(0).rename('corridor_cost').clip(region)

    # Combine all corridor layers
    combined = ee.ImageCollection(corridor_layers).max().rename('corridor_mask')
    cost = combined.multiply(corridor_cost).rename('corridor_cost')

    return cost


def create_wildlife_corridors_mask(
    region: Optional[ee.Geometry] = None
) -> ee.Image:
    """
    Create a binary mask of wildlife corridors (1 = corridor, 0 = not corridor).
    Use as high-cost or barrier in routing.

    Args:
        region: Region of interest

    Returns:
        ee.Image with single band 'corridor_mask' (0 or 1)
    """
    cost_surface = create_wildlife_corridors_cost_surface(region, corridor_cost=1)
    return cost_surface.gt(0).rename('corridor_mask')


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


# Infrastructure-specific weight presets
INFRASTRUCTURE_WEIGHTS = {
    'road': {
        'forest': 1.0,
        'loss_history': 0.5,
        'protected': 10.0,    # High cost but not absolute barrier
        'corridors': 5.0,     # High cost for wildlife corridors
        'slope': 0.5,         # Moderate slope sensitivity
        'rivers': 3.0,        # River crossing cost
    },
    'rail': {
        'forest': 1.5,        # Rail needs wider clearing
        'loss_history': 0.5,
        'protected': 100.0,   # Near-barrier for rail
        'corridors': 10.0,    # Very high cost for corridors
        'slope': 5.0,         # High slope sensitivity (max gradient ~2°)
        'rivers': 10.0,       # Bridges expensive
    },
    'pipeline': {
        'forest': 0.8,
        'loss_history': 0.3,
        'protected': 5.0,
        'corridors': 3.0,
        'slope': 2.0,
        'rivers': 2.0,
    },
    'transmission': {
        'forest': 0.5,        # Narrow corridor
        'loss_history': 0.2,
        'protected': 3.0,
        'corridors': 2.0,
        'slope': 1.0,
        'rivers': 1.0,
    }
}


def create_composite_cost_surface(
    year: int = 2024,
    region: Optional[ee.Geometry] = None,
    weights: Optional[Dict[str, float]] = None,
    infrastructure_type: str = 'road',
    include_corridors: bool = True,
    include_rivers: bool = False
) -> ee.Image:
    """
    Create a composite ecological cost surface combining multiple factors.

    Default weights (can be customized):
    - forest: 1.0 (base forest cover cost)
    - loss_history: 0.5 (historical loss)
    - protected: 10.0 (protected areas - high cost)
    - corridors: 5.0 (wildlife corridors - high cost)
    - slope: 0.5 (terrain slope)
    - rivers: 3.0 (river crossings)

    Args:
        year: Base year for forest cover
        region: Region of interest
        weights: Dict of component weights (overrides infrastructure presets)
        infrastructure_type: 'road', 'rail', 'pipeline', 'transmission' - uses presets
        include_corridors: Include wildlife corridors layer
        include_rivers: Include river crossing cost

    Returns:
        ee.Image with single band 'composite_cost'
    """
    if region is None:
        region = get_india_geometry()

    # Start with infrastructure preset
    if weights is None:
        weights = INFRASTRUCTURE_WEIGHTS.get(infrastructure_type, INFRASTRUCTURE_WEIGHTS['road']).copy()
    else:
        # Merge with preset (user weights override)
        preset = INFRASTRUCTURE_WEIGHTS.get(infrastructure_type, INFRASTRUCTURE_WEIGHTS['road']).copy()
        preset.update(weights)
        weights = preset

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

    # Protected areas cost (use cost surface version, not mask)
    if weights.get('protected', 0) > 0:
        protected_cost = create_protected_areas_cost_surface(region, as_barrier=False)
        base_cost = base_cost.add(protected_cost.multiply(weights['protected']))

    # Wildlife corridors cost
    if include_corridors and weights.get('corridors', 0) > 0:
        corridor_cost = create_wildlife_corridors_cost_surface(region)
        base_cost = base_cost.add(corridor_cost.multiply(weights['corridors']))

    # Slope cost
    if weights.get('slope', 0) > 0:
        slope_cost = create_slope_cost_surface(region)
        base_cost = base_cost.add(slope_cost.multiply(weights['slope']))

    # River crossing cost
    if include_rivers and weights.get('rivers', 0) > 0:
        river_cost = create_river_crossing_cost_surface(region)
        base_cost = base_cost.add(river_cost.multiply(weights['rivers']))

    return base_cost.rename('composite_cost')


def create_river_crossing_cost_surface(
    region: Optional[ee.Geometry] = None,
    river_buffer_m: float = 100.0,
    crossing_cost: float = 100.0
) -> ee.Image:
    """
    Create a cost surface for river crossings.

    Uses HydroSHEDS or HydroRIVERS in GEE for river network.

    Args:
        region: Region of interest
        river_buffer_m: Buffer around rivers where crossing cost applies
        crossing_cost: Additional cost for crossing rivers

    Returns:
        ee.Image with single band 'river_cost'
    """
    if region is None:
        region = get_india_geometry()

    # HydroRIVERS in GEE: 'WWF/HydroRIVERS/v10'
    rivers = ee.FeatureCollection('WWF/HydroRIVERS/v10')

    # Filter to India bounding box (HydroRIVERS doesn't have country field)
    rivers_india = rivers.filterBounds(region)

    # Rasterize rivers
    river_raster = rivers_india.reduceToImage(
        properties=['ORD_FLOW'],  # Stream order
        reducer=ee.Reducer.first()
    ).rename('river')

    # Buffer rivers
    river_buffer = river_raster.gt(0).focal_max(river_buffer_m, 'circle', 'meters')

    # Cost: crossing_cost in buffer, 0 elsewhere
    cost = river_buffer.multiply(crossing_cost).rename('river_cost')

    return cost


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