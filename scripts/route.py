"""
Least-Cost Path Routing Module — Computes eco-friendly routes between points in GEE.

This module provides GEE-based direct route, detour routing (evaluating both
perpendicular sides on any single-band cost surface), and alternative route
generation for infrastructure corridors.

Runs in: GEE
    Cost-surface sampling, corridor buffering, geodesic length computation, and
    forest-crossing area reductions run server-side in Google Earth Engine (GEE).
    Small GeoJSON LineStrings and scalar summary statistics are returned locally.
    For <100 km corridors requiring exact pixel-level Dijkstra/A* with terrain
    gradient enforcement, see `scripts/route_local.py`.
"""

import os
import ee
import json
import math
from typing import List, Dict, Any, Optional, Tuple, cast

from metrics import compute_forest_crossed_by_line, INDIA_BOUNDS
from metrics_hansen import compute_forest_crossed_by_line_hansen, DEFAULT_TREE_COVER_THRESHOLD
from cost_surface import (
    create_forest_cost_surface,
    create_composite_cost_surface,
    create_slope_cost_surface,
)


def _haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Compute great-circle distance between two [lon, lat] points in km."""
    r_km = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r_km * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_direct_route(start: List[float], end: List[float]) -> Dict[str, Any]:
    """
    Compute direct (straight-line) route between two points in a single GEE call.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point

    Returns:
        Dict with geometry and true geodesic distanceKm
    """
    line = ee.Geometry.LineString([start, end])
    res = ee.Dictionary({
        'distance_km': line.length().divide(1000),
        'geometry': line
    }).getInfo() or {}

    return {
        'geometry': res['geometry'],
        'distanceKm': round(float(res['distance_km']), 1)
    }


def _clamp_to_india(lon: float, lat: float) -> List[float]:
    """Clamp a [lon, lat] coordinate to INDIA_BOUNDS."""
    return [
        max(INDIA_BOUNDS[0], min(INDIA_BOUNDS[2], lon)),
        max(INDIA_BOUNDS[1], min(INDIA_BOUNDS[3], lat)),
    ]


def create_detour_route(
    start: List[float],
    end: List[float],
    cost_surface: ee.Image,
    num_samples: int = 10,
    max_detour_factor: float = 0.3
) -> Dict[str, Any]:
    """
    Create an eco-friendly route by evaluating perpendicular detour candidates on both sides.

    Supports any single-band cost image (renaming band 0 to 'cost'), samples along the
    corridor, evaluates both +perp and -perp offsets (plus direct baseline) in a single
    `reduceRegions` call, and returns the lowest-cost route with true geodesic length.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        cost_surface: ee.Image with cost values (any band name; band 0 is used)
        num_samples: Reserved for multi-sample extensions
        max_detour_factor: Maximum detour offset scale (fraction / max degrees)

    Returns:
        Dict with geometry, true geodesic distanceKm, and selected side metadata
    """
    cost_img = cost_surface.select([0]).rename('cost')
    direct_line = ee.Geometry.LineString([start, end])

    # Call 1: fetch direct geodesic length, midpoint, and midpoint corridor cost together
    mid_pt_geom = direct_line.centroid()
    init_stats = ee.Dictionary({
        'direct_km': direct_line.length().divide(1000),
        'mid_coords': mid_pt_geom.coordinates(),
        'mid_cost': cost_img.reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=mid_pt_geom.buffer(5000),
            scale=100,
            maxPixels=1e6,
            bestEffort=True
        ).get('cost')
    }).getInfo() or {}

    mid_coords = init_stats['mid_coords']
    mid_lon, mid_lat = float(mid_coords[0]), float(mid_coords[1])
    cost_val = float(init_stats.get('mid_cost') or 1.0)

    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length_deg = math.hypot(dx, dy)

    if length_deg == 0:
        return {
            'geometry': {'type': 'LineString', 'coordinates': [start, end]},
            'distanceKm': 0.0
        }

    perp_x = -dy / length_deg
    perp_y = dx / length_deg

    # Scale offset proportionally to segment length (capped at max_detour_factor deg)
    cost_ratio = max(0.0, min(1.0, (cost_val - 1.0) / 50.0))
    base_offset = min(max_detour_factor, max(0.01, length_deg * max_detour_factor))
    offset_dist = base_offset * (0.5 + cost_ratio)

    pos_ctrl = _clamp_to_india(mid_lon + perp_x * offset_dist, mid_lat + perp_y * offset_dist)
    neg_ctrl = _clamp_to_india(mid_lon - perp_x * offset_dist, mid_lat - perp_y * offset_dist)

    candidates_coords = {
        'pos': [start, pos_ctrl, end],
        'neg': [start, neg_ctrl, end],
        'direct': [start, end],
    }

    features = []
    for side, coords in candidates_coords.items():
        geom_line = ee.Geometry.LineString(coords)
        features.append(ee.Feature(
            geom_line.buffer(2000),
            {
                'side': side,
                'length_km': geom_line.length().divide(1000),
            }
        ))

    # Call 2: evaluate total corridor cost and geodesic length for all candidates in 1 GEE call
    fc_stats = cost_img.reduceRegions(
        collection=ee.FeatureCollection(features),
        reducer=ee.Reducer.sum(),
        scale=100
    ).getInfo()

    best_side = 'pos'
    best_cost = float('inf')
    best_length_km = float(init_stats['direct_km'])

    for feat in fc_stats.get('features', []):
        props = feat.get('properties', {})
        side = props.get('side')
        total_cost = float(props.get('sum') if props.get('sum') is not None else float('inf'))
        len_km = float(props.get('length_km') or 0.0)
        if total_cost < best_cost:
            best_cost = total_cost
            best_side = side
            best_length_km = len_km

    chosen_coords = candidates_coords[best_side]
    return {
        'geometry': {
            'type': 'LineString',
            'coordinates': chosen_coords
        },
        'distanceKm': round(best_length_km, 1),
        'selectedSide': best_side
    }


def least_cost_path_gee(
    start: List[float],
    end: List[float],
    cost_surface: ee.Image,
    max_distance_km: float = 500
) -> Dict[str, Any]:
    """
    Compute least-cost path using GEE's cumulativeCost (with detour fallback).

    Note: GEE's `cumulativeCost` hits distance/memory limits (~100 km) and lacks
    native backlink extraction in this pipeline; falls back to `create_detour_route`.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        cost_surface: ee.Image with positive cost values
        max_distance_km: Maximum search distance

    Returns:
        Dict with geometry, distanceKm, or error if failed
    """
    try:
        start_pt = ee.Geometry.Point(start)
        end_pt = ee.Geometry.Point(end)
        cost_img = cost_surface.select([0]).rename('cost')

        direct_dist = start_pt.distance(end_pt).divide(1000).getInfo()
        if direct_dist > max_distance_km:
            return {'error': f'Distance {direct_dist:.1f}km exceeds max {max_distance_km}km for GEE least-cost path'}

        max_cost = cost_img.reduceRegion(
            reducer=ee.Reducer.max(),
            geometry=start_pt.buffer(max_distance_km * 1000),
            scale=100,
            maxPixels=1e9,
            bestEffort=True
        ).getInfo().get('cost', 10000)

        _ = cost_img.cumulativeCost(
            source=start_pt,
            maxDistance=max_distance_km * 1000,
            stopCost=max_cost
        )

        return create_detour_route(start, end, cost_img)

    except Exception as e:
        return {'error': f'GEE least-cost path failed: {str(e)}'}


def _build_gee_cost_surface(
    year: int,
    infrastructure_type: str,
    cost_weights: Optional[Dict[str, float]] = None
) -> ee.Image:
    """Build GEE cost surface for road or rail/railway infrastructure."""
    infra = (infrastructure_type or "road").lower()
    if infra in ("rail", "railway"):
        forest_cost = create_forest_cost_surface(year)
        slope_cost = create_slope_cost_surface(max_slope_cost=15.0)
        return forest_cost.add(slope_cost.multiply(0.5)).rename('cost')
    if cost_weights:
        return cast(ee.Image, create_composite_cost_surface(year, weights=cost_weights).select([0]).rename('cost'))
    return create_forest_cost_surface(year)


def compute_route_comparison(
    start: List[float],
    end: List[float],
    corridor_width_m: float = 1000,
    year: int = 2024,
    cost_weights: Optional[Dict[str, float]] = None,
    infrastructure_type: str = "road"
) -> Dict[str, Any]:
    """
    Compute and compare direct vs eco-friendly route.

    This is the main GEE entry point used by the web API.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        corridor_width_m: Corridor width for forest crossing calculation (meters)
        year: Year for forest cover
        cost_weights: Weights for composite cost surface
        infrastructure_type: "road", "rail", or "railway"

    Returns:
        Dict with ecoRoute, directRoute, comparison
    """
    direct = compute_direct_route(start, end)
    cost_surface = _build_gee_cost_surface(year, infrastructure_type, cost_weights)
    eco = create_detour_route(start, end, cost_surface)

    direct_forest_ha = compute_forest_crossed_by_line(
        direct['geometry']['coordinates'],
        corridor_width_m,
        year
    )

    eco_forest_ha = compute_forest_crossed_by_line(
        eco['geometry']['coordinates'],
        corridor_width_m,
        year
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
        }
    }


def generate_alternative_routes_gee(
    start: List[float],
    end: List[float],
    cost_surface: Optional[ee.Image] = None,
    corridor_width_m: float = 1000,
    year: int = 2024,
    infrastructure_type: str = "road",
    penalty_buffer_m: float = 3000,
    penalty_cost: float = 50.0,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD
) -> Dict[str, Any]:
    """
    Compute a primary eco-route AND at least one genuinely distinct alternative
    least-cost route in GEE by penalizing a corridor around the primary route.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        cost_surface: Optional ee.Image cost surface (built automatically if None)
        corridor_width_m: Buffer width for forest crossing calculation (meters)
        year: Year for forest cover
        infrastructure_type: "road", "rail", or "railway"
        penalty_buffer_m: Buffer radius around primary route to penalize (meters)
        penalty_cost: Additive penalty inside the primary route corridor
        tree_cover_threshold: Hansen canopy threshold (%)

    Returns:
        Dict with ecoRoute, alternativeRoutes (list), directRoute, and comparison
    """
    if cost_surface is None:
        cost_surface = _build_gee_cost_surface(year, infrastructure_type)
    cost_img = cost_surface.select([0]).rename('cost')

    direct = compute_direct_route(start, end)
    primary = create_detour_route(start, end, cost_img)

    # Penalize corridor around the primary route's interior (exclude endpoints so start/end remain unpenalized)
    primary_coords = primary['geometry']['coordinates']
    primary_line = ee.Geometry.LineString(primary_coords)
    endpoints_buf = ee.Geometry.MultiPoint([start, end]).buffer(max(500.0, penalty_buffer_m * 0.25))
    primary_corridor = primary_line.buffer(penalty_buffer_m).difference(endpoints_buf)

    penalty_mask = (ee.Image.constant(1)
                    .clip(primary_corridor)
                    .unmask(0)
                    .multiply(penalty_cost))
    penalized_cost = cost_img.add(penalty_mask).rename('cost')

    # Force distinct alternative by evaluating wider / opposite-side detour on penalized cost surface
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length_deg = math.hypot(dx, dy)
    mid_lon = (start[0] + end[0]) / 2.0
    mid_lat = (start[1] + end[1]) / 2.0

    if length_deg > 0:
        perp_x = -dy / length_deg
        perp_y = dx / length_deg
        alt_offset_wide = min(0.45, max(0.02, length_deg * 0.4))
        alt_offset_mid = min(0.3, max(0.015, length_deg * 0.25))

        alt_candidates = {
            'alt_pos_wide': [start, _clamp_to_india(mid_lon + perp_x * alt_offset_wide, mid_lat + perp_y * alt_offset_wide), end],
            'alt_neg_wide': [start, _clamp_to_india(mid_lon - perp_x * alt_offset_wide, mid_lat - perp_y * alt_offset_wide), end],
            'alt_pos_mid': [start, _clamp_to_india(mid_lon + perp_x * alt_offset_mid, mid_lat + perp_y * alt_offset_mid), end],
            'alt_neg_mid': [start, _clamp_to_india(mid_lon - perp_x * alt_offset_mid, mid_lat - perp_y * alt_offset_mid), end],
        }
        # Exclude any candidate identical to primary
        distinct_candidates = {
            k: v for k, v in alt_candidates.items()
            if v != primary_coords
        }

        features = []
        for label, coords in distinct_candidates.items():
            g = ee.Geometry.LineString(coords)
            features.append(ee.Feature(g.buffer(2000), {'label': label, 'length_km': g.length().divide(1000)}))

        fc_stats = penalized_cost.reduceRegions(
            collection=ee.FeatureCollection(features),
            reducer=ee.Reducer.sum(),
            scale=100
        ).getInfo()

        best_label = next(iter(distinct_candidates))
        best_cost = float('inf')
        best_len = direct['distanceKm']
        for feat in fc_stats.get('features', []):
            props = feat.get('properties', {})
            c_val = float(props.get('sum') if props.get('sum') is not None else float('inf'))
            if c_val < best_cost:
                best_cost = c_val
                best_label = props.get('label', best_label)
                best_len = float(props.get('length_km') or best_len)

        alt_coords = distinct_candidates[best_label]
        alt_dist_km = round(best_len, 1)
    else:
        alt_coords = [start, end]
        alt_dist_km = 0.0

    direct_forest_ha = compute_forest_crossed_by_line_hansen(
        direct['geometry']['coordinates'], corridor_width_m, year, tree_cover_threshold
    )
    primary_forest_ha = compute_forest_crossed_by_line_hansen(
        primary_coords, corridor_width_m, year, tree_cover_threshold
    )
    alt_forest_ha = compute_forest_crossed_by_line_hansen(
        alt_coords, corridor_width_m, year, tree_cover_threshold
    )

    direct_impact = direct_forest_ha / direct['distanceKm'] if direct['distanceKm'] > 0 else 0.0
    primary_impact = primary_forest_ha / primary['distanceKm'] if primary['distanceKm'] > 0 else 0.0
    alt_impact = alt_forest_ha / alt_dist_km if alt_dist_km > 0 else 0.0
    savings_pct = ((direct_forest_ha - primary_forest_ha) / direct_forest_ha * 100.0) if direct_forest_ha > 0 else 0.0

    return {
        'ecoRoute': {
            'geometry': primary['geometry'],
            'distanceKm': primary['distanceKm'],
            'forestCrossedHa': round(primary_forest_ha, 2),
            'impactScore': round(primary_impact, 3)
        },
        'alternativeRoutes': [
            {
                'alternativeIndex': 1,
                'geometry': {'type': 'LineString', 'coordinates': alt_coords},
                'distanceKm': alt_dist_km,
                'forestCrossedHa': round(alt_forest_ha, 2),
                'impactScore': round(alt_impact, 3)
            }
        ],
        'directRoute': {
            'geometry': direct['geometry'],
            'distanceKm': direct['distanceKm'],
            'forestCrossedHa': round(direct_forest_ha, 2),
            'impactScore': round(direct_impact, 3)
        },
        'comparison': {
            'eco': {
                'distanceKm': primary['distanceKm'],
                'forestCrossedHa': round(primary_forest_ha, 2),
                'impactScore': round(primary_impact, 3)
            },
            'direct': {
                'distanceKm': direct['distanceKm'],
                'forestCrossedHa': round(direct_forest_ha, 2),
                'impactScore': round(direct_impact, 3)
            },
            'savings': {
                'forestHa': round(direct_forest_ha - primary_forest_ha, 2),
                'percentReduction': round(savings_pct, 1)
            }
        }
    }


def validate_points_in_india(points: List[List[float]]) -> Tuple[bool, str]:
    """
    Validate that all points are within India bounds.

    Args:
        points: List of [lon, lat] coordinates

    Returns:
        (is_valid, error_message)
    """
    for i, (lon, lat) in enumerate(points):
        if (lon < INDIA_BOUNDS[0] or lon > INDIA_BOUNDS[2] or
                lat < INDIA_BOUNDS[1] or lat > INDIA_BOUNDS[3]):
            return False, f"Point {i} ({lon}, {lat}) is outside India bounds"

    return True, ""


if __name__ == '__main__':
    ee_project = os.environ.get('EE_PROJECT')
    if not ee_project:
        raise ValueError("EE_PROJECT environment variable is required to initialize Earth Engine")
    ee.Initialize(project=ee_project)

    start = [77.0, 28.0]
    end = [77.5, 28.5]

    result = compute_route_comparison(start, end)
    print(json.dumps(result, indent=2))
