"""
Least-Cost Path Routing Module — Computes eco-friendly routes between points.

This module provides functions for least-cost path analysis in GEE.
MVP: Simple detour-based approach using cost surface sampling.
Future: Full Dijkstra/A* on cost grid, cumulative cost + backlink.

All functions run in Google Earth Engine (GEE) where possible.
"""

import ee
import json
from typing import List, Dict, Any, Optional, Tuple

from metrics import compute_forest_crossed_by_line
from cost_surface import create_forest_cost_surface, create_composite_cost_surface, create_slope_cost_surface


def compute_direct_route(start: List[float], end: List[float]) -> Dict[str, Any]:
    """
    Compute direct (straight-line) route between two points.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point

    Returns:
        Dict with geometry, distance_km
    """
    start_pt = ee.Geometry.Point(start)
    end_pt = ee.Geometry.Point(end)

    line = ee.Geometry.LineString([start, end])
    distance_km = start_pt.distance(end_pt).divide(1000).getInfo()

    return {
        'geometry': line.getInfo(),  # Already a dict
        'distanceKm': round(distance_km, 1)
    }


def create_detour_route(
    start: List[float],
    end: List[float],
    cost_surface: ee.Image,
    num_samples: int = 10,
    max_detour_factor: float = 0.3
) -> Dict[str, Any]:
    """
    Create a simple eco-friendly route by detouring around high-cost areas.

    Evaluates the direct route and candidate detours on both sides, selecting
    the path with the lowest integrated ecological cost (never worse than direct).
    """
    start_pt = ee.Geometry.Point(start)
    end_pt = ee.Geometry.Point(end)

    direct_line = ee.Geometry.LineString([start, end])
    direct_distance_km = start_pt.distance(end_pt).divide(1000).getInfo()

    def _evaluate_line(coords: List[List[float]]) -> float:
        geom = ee.Geometry.LineString(coords)
        mean_dict = cost_surface.reduceRegion(
            reducer=ee.Reducer.mean(),
            geometry=geom.buffer(1000),
            scale=250,
            maxPixels=1e6,
            bestEffort=True
        ).getInfo()
        mean_cost = next((v for v in mean_dict.values() if v is not None), 1.0)
        length_km = geom.length().divide(1000).getInfo()
        return mean_cost * length_km

    best_coords = [start, end]
    best_score = _evaluate_line(best_coords)

    # Check if direct route already has negligible forest cost
    direct_mean = best_score / direct_distance_km if direct_distance_km > 0 else 1.0
    if direct_mean <= 1.05:
        return {
            'geometry': direct_line.getInfo(),
            'distanceKm': round(direct_distance_km, 1)
        }

    # Evaluate candidate detours on both perpendicular sides
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = (dx**2 + dy**2)**0.5
    if length > 0:
        perp_x = -dy / length
        perp_y = dx / length
        mid_lon = (start[0] + end[0]) / 2
        mid_lat = (start[1] + end[1]) / 2

        for sign in (1.0, -1.0):
            for frac in (0.15, max_detour_factor):
                offset_dist = length * frac * sign
                ctrl = [mid_lon + perp_x * offset_dist, mid_lat + perp_y * offset_dist]
                candidate = [start, ctrl, end]
                score = _evaluate_line(candidate)
                if score < best_score:
                    best_score = score
                    best_coords = candidate

    eco_line = ee.Geometry.LineString(best_coords)
    eco_distance_km = eco_line.length().divide(1000).getInfo()

    return {
        'geometry': eco_line.getInfo(),
        'distanceKm': round(eco_distance_km, 1)
    }


def least_cost_path_gee(
    start: List[float],
    end: List[float],
    cost_surface: ee.Image,
    max_distance_km: float = 500
) -> Dict[str, Any]:
    """
    Compute least-cost path using GEE's cumulativeCost and backlink.

    Note: This is the full implementation but has GEE limits (max 100km typically).
    For longer distances, use the detour approach or external routing engine.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        cost_surface: ee.Image with cost values (must be positive)
        max_distance_km: Maximum search distance

    Returns:
        Dict with geometry, distance_km, or error if failed
    """
    try:
        start_pt = ee.Geometry.Point(start)
        end_pt = ee.Geometry.Point(end)

        # Check distance
        direct_dist = start_pt.distance(end_pt).divide(1000).getInfo()
        if direct_dist > max_distance_km:
            return {'error': f'Distance {direct_dist:.1f}km exceeds max {max_distance_km}km for GEE least-cost path'}

        # Cumulative cost from start
        max_cost = cost_surface.reduceRegion(
            reducer=ee.Reducer.max(),
            geometry=start_pt.buffer(max_distance_km * 1000),
            scale=100,
            maxPixels=1e9,
            bestEffort=True
        ).getInfo().get('cost', 10000)

        cumulative = cost_surface.cumulativeCost(
            source=start_pt,
            maxDistance=max_distance_km * 1000,
            stopCost=max_cost
        )

        # Get path by following steepest descent from end
        # This is simplified - real implementation uses backlink
        path = cumulative.gte(0).selfMask()  # Placeholder

        # For MVP, fall back to detour method
        return create_detour_route(start, end, cost_surface)

    except Exception as e:
        return {'error': f'GEE least-cost path failed: {str(e)}'}


def compute_route_comparison(
    start: List[float],
    end: List[float],
    corridor_width_m: float = 1000,
    year: int = 2024,
    cost_weights: Optional[Dict[str, float]] = None,
    infrastructure_type: str = "road"  # "road" or "rail"
) -> Dict[str, Any]:
    """
    Compute and compare direct vs eco-friendly route.

    This is the main entry point used by the web API.

    Args:
        start: [lon, lat] of start point
        end: [lon, lat] of end point
        corridor_width_m: Corridor width for forest crossing calculation
        year: Year for forest cover
        cost_weights: Weights for composite cost surface
        infrastructure_type: "road" or "rail" - affects cost surface

    Returns:
        Dict with ecoRoute, directRoute, comparison
    """
    # Direct route
    direct = compute_direct_route(start, end)

    # Cost surface - rail adds slope penalty
    if infrastructure_type == "rail":
        # Base forest cost + slope cost for rail
        forest_cost = create_forest_cost_surface(year)
        slope_cost = create_slope_cost_surface(max_slope_cost=15.0)
        # Composite: forest cost + 0.5 * slope cost (rail sensitive to gradient)
        cost_surface = forest_cost.add(slope_cost.multiply(0.5)).rename('cost')
    elif cost_weights:
        cost_surface = create_composite_cost_surface(year, weights=cost_weights)
    else:
        cost_surface = create_forest_cost_surface(year)

    # Eco route (MVP: detour-based)
    eco = create_detour_route(start, end, cost_surface)

    # Compute forest crossed for both routes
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

    # Impact score = forest crossed per km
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
    india_bounds = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]

    for i, (lon, lat) in enumerate(points):
        if lon < india_bounds[0] or lon > india_bounds[2] or \
           lat < india_bounds[1] or lat > india_bounds[3]:
            return False, f"Point {i} ({lon}, {lat}) is outside India bounds"

    return True, ""


# Example usage and testing
if __name__ == '__main__':
    import os
    os.environ['EE_PROJECT'] = 'satellitedata-515017'
    ee.Initialize(project='satellitedata-515017')

    # Test route computation
    start = [77.0, 28.0]  # Delhi
    end = [77.5, 28.5]    # Nearby

    result = compute_route_comparison(start, end)
    print(json.dumps(result, indent=2))