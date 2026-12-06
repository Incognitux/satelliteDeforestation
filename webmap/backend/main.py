"""
ForestWatch — FastAPI Backend
Serves tile endpoints and API for the interactive map.
"""

import os
import json
import ee
import uuid
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import uvicorn

# Import script modules
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
from metrics import compute_metrics_for_geometry, compute_forest_crossed_by_line
from metrics_hansen import (
    compute_metrics_hansen,
    compute_forest_crossed_by_line_hansen,
    export_cost_grid_for_routing,
    get_forest_mask_year,
    get_annual_loss_mask,
    DEFAULT_TREE_COVER_THRESHOLD,
    MIN_MAPPING_UNIT_HA,
    PERSISTENCE_YEARS
)
from cost_surface import create_forest_cost_surface, create_composite_cost_surface
from route import compute_route_comparison, validate_points_in_india
from route_local import compute_route_local, compute_route_gee_hansen, RoutingConfig
from database import get_metrics as get_cached_metrics, get_state_geometry, get_district_geometry, get_metrics_stats

# ============================================
# Configuration
# ============================================
EE_PROJECT = os.environ.get('EE_PROJECT', 'satellitedata-515017')
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
INDIA_CENTER = [83.0, 22.0]  # [lon, lat]

# Forest definition parameters (consistent with cost surface)
TREE_COVER_THRESHOLD = 30
# Corridor width for forest crossing calculation (meters) - wider to ensure pixel coverage at 30m scale
FOREST_CORRIDOR_WIDTH_M = 2000

# Async job storage (in-memory for MVP; use Redis in production)
jobs: Dict[str, Dict[str, Any]] = {}
job_executor = ThreadPoolExecutor(max_workers=4)

def run_metrics_job(job_id: str, geometry: Dict[str, Any], year_start: int, year_end: int):
    """Background task to compute metrics (Dynamic World - legacy)."""
    try:
        jobs[job_id]['status'] = 'running'
        ee_geom = ee.Geometry(geometry)
        metrics = compute_metrics_for_geometry(ee_geom, year_start, year_end)
        jobs[job_id]['status'] = 'completed'
        jobs[job_id]['result'] = metrics
    except Exception as e:
        jobs[job_id]['status'] = 'failed'
        jobs[job_id]['error'] = str(e)


def run_metrics_job_hansen(
    job_id: str,
    geometry: Dict[str, Any],
    year_start: int,
    year_end: int,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    min_mapping_unit_ha: float = MIN_MAPPING_UNIT_HA,
    persistence_years: int = PERSISTENCE_YEARS
):
    """Background task to compute metrics using Hansen GFC."""
    try:
        jobs[job_id]['status'] = 'running'
        ee_geom = ee.Geometry(geometry)
        metrics = compute_metrics_hansen(
            ee_geom,
            year_start=year_start,
            year_end=year_end,
            tree_cover_threshold=tree_cover_threshold,
            min_mapping_unit_ha=min_mapping_unit_ha,
            persistence_years=persistence_years
        )
        jobs[job_id]['status'] = 'completed'
        jobs[job_id]['result'] = metrics
    except Exception as e:
        jobs[job_id]['status'] = 'failed'
        jobs[job_id]['error'] = str(e)

# Initialize Earth Engine
def init_ee():
    try:
        ee.Initialize(project=EE_PROJECT)
        print(f"Earth Engine initialized with project: {EE_PROJECT}")
    except Exception as e:
        print(f"EE Initialization failed: {e}")
        raise

init_ee()

# ============================================
# FastAPI App
# ============================================
app = FastAPI(
    title="ForestWatch API",
    description="Backend for India forest cover monitoring and eco-friendly routing",
    version="0.1.0"
)

# CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============================================
# Pydantic Models
# ============================================
class RouteRequest(BaseModel):
    start: List[float]  # [lon, lat]
    end: List[float]    # [lon, lat]
    infrastructure_type: Optional[str] = "road"  # "road" | "railway"
    use_local_routing: Optional[bool] = True  # Use local Dijkstra vs GEE detour

class MetricsRequest(BaseModel):
    geometry: Dict[str, Any]  # GeoJSON geometry
    year_start: int = 2015
    year_end: int = 2024
    # Optional: if provided, check database cache first
    region_type: Optional[str] = None  # "state" | "district"
    region_name: Optional[str] = None
    state_name: Optional[str] = None  # for districts
    # Hansen-specific parameters
    tree_cover_threshold: Optional[int] = DEFAULT_TREE_COVER_THRESHOLD
    min_mapping_unit_ha: Optional[float] = MIN_MAPPING_UNIT_HA
    persistence_years: Optional[int] = PERSISTENCE_YEARS
    use_hansen: Optional[bool] = True  # Use Hansen GFC vs Dynamic World

# ============================================
# GEE Helper Functions
# ============================================
def get_india_geometry():
    """Returns India boundary as EE Geometry."""
    return ee.Geometry.Rectangle(INDIA_BOUNDS)

def get_dynamic_world_forest(year: int) -> ee.Image:
    """
    Get forest cover mask from Dynamic World for a given year.
    Dynamic World class 1 = trees (forest).
    """
    start = f"{year}-01-01"
    end = f"{year}-12-31"

    dw = (ee.ImageCollection('GOOGLE/DYNAMICWORLD/V1')
          .filterBounds(get_india_geometry())
          .filterDate(start, end)
          .mode())

    # Class 1 = trees
    forest = dw.select('label').eq(1).rename(f'forest_{year}')
    return forest

# ============================================
# API Endpoints
# ============================================

@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok", "service": "ForestWatch API"}

@app.get("/api/cache/stats")
async def get_cache_stats():
    """Get database cache statistics."""
    try:
        stats = get_metrics_stats()
        return JSONResponse(content=stats)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get cache stats: {str(e)}")

@app.get("/api/states")
async def get_states():
    """
    Return Indian state boundaries (GAUL 2025 Level 1 + custom) as GeoJSON.
    """
    try:
        # GAUL 2025 Level 1 - states (latest version)
        gaul = ee.FeatureCollection('FAO/GAUL/2025/level1')

        # Filter to India (GAUL0_NAME = 'India')
        india_states = gaul.filter(ee.Filter.eq('GAUL0_NAME', 'India'))

        # Convert to GeoJSON
        geojson = india_states.getInfo()

        # Extract only features - strip GEE metadata (columns, version, id, properties)
        features = geojson.get('features', [])

        # Simplify properties (GAUL 2025 uses GAUL1_NAME for states)
        for feature in features:
            props = feature['properties']
            feature['properties'] = {
                'ADM1_NAME': props.get('GAUL1_NAME', 'Unknown'),
                'ADM1_CODE': props.get('GAUL1_CODE', '')
            }

        # Return clean GeoJSON FeatureCollection
        clean_geojson = {
            'type': 'FeatureCollection',
            'features': features
        }
        return JSONResponse(content=clean_geojson)

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load states: {str(e)}")

@app.get("/api/districts")
async def get_districts(state: str = Query(..., description="State name (GAUL1_NAME)")):
    """
    Return district boundaries (GAUL 2025 Level 2) for a given state as GeoJSON.
    """
    try:
        # GAUL 2025 Level 2 - districts (latest version)
        gaul = ee.FeatureCollection('FAO/GAUL/2025/level2')

        # Filter to India and the specific state
        india_districts = gaul.filter(ee.Filter.eq('GAUL0_NAME', 'India'))
        state_districts = india_districts.filter(ee.Filter.eq('GAUL1_NAME', state))

        # Check if any features
        count = state_districts.size().getInfo()
        if count == 0:
            raise HTTPException(status_code=404, detail=f"No districts found for state: {state}")

        geojson = state_districts.getInfo()

        # Simplify properties (GAUL 2025 uses GAUL2_NAME for districts)
        for feature in geojson['features']:
            props = feature['properties']
            feature['properties'] = {
                'ADM2_NAME': props.get('GAUL2_NAME', 'Unknown'),
                'ADM1_NAME': props.get('GAUL1_NAME', state),
                'ADM2_CODE': props.get('GAUL2_CODE', '')
            }

        return JSONResponse(content=geojson)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load districts: {str(e)}")

@app.post("/api/metrics")
async def get_metrics(request: MetricsRequest):
    """
    Compute forest metrics for a given geometry and year range.
    Uses Hansen GFC by default (more accurate), falls back to Dynamic World.
    Returns immediately with a job ID for async polling, or cached results if available.
    """
    try:
        # Parse geometry
        if request.geometry.get('type') == 'Feature':
            geom = request.geometry['geometry']
        else:
            geom = request.geometry

        ee_geom = ee.Geometry(geom)

        # Validate within India bounds
        bounds = ee_geom.bounds().getInfo()
        coords = bounds['coordinates'][0]
        lons = [c[0] for c in coords]
        lats = [c[1] for c in coords]
        if min(lons) < INDIA_BOUNDS[0] or max(lons) > INDIA_BOUNDS[2] or \
           min(lats) < INDIA_BOUNDS[1] or max(lats) > INDIA_BOUNDS[3]:
            raise HTTPException(status_code=400, detail="Geometry must be within India bounds")

        # Check database cache first if region info provided
        if request.region_type and request.region_name:
            cached = get_cached_metrics(
                region_type=request.region_type,
                region_name=request.region_name,
                year_start=request.year_start,
                year_end=request.year_end,
                state_name=request.state_name
            )
            if cached:
                print(f"Cache hit: {request.region_type} {request.region_name}")
                return JSONResponse(content=cached)

        # Create async job
        job_id = str(uuid.uuid4())
        jobs[job_id] = {
            'status': 'pending',
            'created_at': time.time(),
            'geometry': geom,
            'year_start': request.year_start,
            'year_end': request.year_end
        }

        # Submit to thread pool - use Hansen GFC by default
        if request.use_hansen:
            job_executor.submit(
                run_metrics_job_hansen,
                job_id,
                geom,
                request.year_start,
                request.year_end,
                request.tree_cover_threshold,
                request.min_mapping_unit_ha,
                request.persistence_years
            )
        else:
            job_executor.submit(run_metrics_job, job_id, geom, request.year_start, request.year_end)

        return JSONResponse(content={
            'job_id': job_id,
            'status': 'pending',
            'message': 'Metrics computation started. Poll /api/metrics/status/{job_id} for results.',
            'method': 'hansen_gfc' if request.use_hansen else 'dynamic_world'
        })

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start metrics job: {str(e)}")

@app.get("/api/metrics/status/{job_id}")
async def get_metrics_status(job_id: str):
    """Poll for metrics job status and results."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    return JSONResponse(content={
        'job_id': job_id,
        'status': job['status'],
        'result': job.get('result'),
        'error': job.get('error')
    })

@app.get("/api/metrics")
async def get_metrics_get(
    geometry: str = Query(..., description="GeoJSON geometry as JSON string"),
    year_start: int = Query(2015),
    year_end: int = Query(2024)
):
    """GET version of metrics endpoint - synchronous for simple queries."""
    try:
        geom = json.loads(geometry)
        request = MetricsRequest(geometry=geom, year_start=year_start, year_end=year_end)
        # For GET, run synchronously (small geometries only)
        ee_geom = ee.Geometry(geom)
        metrics = compute_metrics_for_geometry(ee_geom, request.year_start, request.year_end)
        return JSONResponse(content=metrics)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid geometry JSON")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to compute metrics: {str(e)}")

# Default tree cover threshold for forest definition (consistent with cost surface)
TREE_COVER_THRESHOLD = 30
# Corridor width for forest crossing calculation (meters) - wider to ensure pixel coverage at 30m scale
FOREST_CORRIDOR_WIDTH_M = 2000

@app.post("/api/route")
async def generate_route(request: RouteRequest):
    """
    Generate eco-friendly route between two points.

    Uses GEE detour method with Hansen GFC cost surface (recommended).
    Local Dijkstra routing is available for shorter distances (< 100km).
    """
    try:
        # Validate points
        is_valid, error = validate_points_in_india([request.start, request.end])
        if not is_valid:
            raise HTTPException(status_code=400, detail=error)

        # Check distance for local routing eligibility
        from route import compute_direct_route
        direct = compute_direct_route(request.start, request.end)
        distance_km = direct['distanceKm']

        # Use local routing only for shorter distances to avoid pixel limit
        use_local = request.use_local_routing and distance_km < 100

        if use_local:
            # Export cost grid and run local Dijkstra
            cost_grid_data = export_cost_grid_for_routing(
                start=request.start,
                end=request.end,
                buffer_km=2,  # Small buffer for local routing
                year=2024,
                infrastructure_type=request.infrastructure_type,
                routing_scale=100
            )

            config = RoutingConfig(
                resolution_m=100,
                max_gradient_deg=30.0 if request.infrastructure_type == "road" else 2.0,
                corridor_width_m=60.0 if request.infrastructure_type == "road" else 30.0,
                enforce_max_gradient=True,
                use_astar=True
            )

            local_result = compute_route_local(cost_grid_data, config)

            # Compute forest crossed for both using Hansen (consistent threshold & wider corridor)
            direct_forest_ha = compute_forest_crossed_by_line_hansen(
                direct['geometry']['coordinates'],
                FOREST_CORRIDOR_WIDTH_M, 2024, TREE_COVER_THRESHOLD
            )
            eco_forest_ha = compute_forest_crossed_by_line_hansen(
                local_result['geometry']['coordinates'],
                FOREST_CORRIDOR_WIDTH_M, 2024, TREE_COVER_THRESHOLD
            )

            direct_impact = direct_forest_ha / direct['distanceKm'] if direct['distanceKm'] > 0 else 0
            eco_impact = eco_forest_ha / local_result['distanceKm'] if local_result['distanceKm'] > 0 else 0

            savings_percent = ((direct_forest_ha - eco_forest_ha) / direct_forest_ha * 100) if direct_forest_ha > 0 else 0

            result = {
                'ecoRoute': {
                    'geometry': local_result['geometry'],
                    'distanceKm': local_result['distanceKm'],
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
                        'distanceKm': local_result['distanceKm'],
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
                'method': 'local_dijkstra'
            }
        else:
            # Use GEE detour method with Hansen GFC cost surface
            result = compute_route_gee_hansen(
                start=request.start,
                end=request.end,
                corridor_width_m=1000,
                year=2024,
                tree_cover_threshold=TREE_COVER_THRESHOLD,
                infrastructure_type=request.infrastructure_type
            )

        return JSONResponse(content=result)

    except HTTPException:
        raise
    except Exception as e:
        # Fallback to original GEE method
        try:
            result = compute_route_comparison(
                start=request.start,
                end=request.end,
                corridor_width_m=1000,
                year=2024,
                cost_weights=None,
                infrastructure_type=request.infrastructure_type
            )
            result['method'] = 'gee_detour_fallback'
            result['fallback_reason'] = str(e)
            return JSONResponse(content=result)
        except Exception as e2:
            raise HTTPException(status_code=500, detail=f"Failed to generate route: {str(e2)}")

# ============================================
# Tile Endpoints
# ============================================
@app.get("/tiles/forest-cover/{z}/{x}/{y}.png")
async def forest_cover_tile(z: int, x: int, y: int, year: int = Query(2024, ge=2000, le=2024)):
    """
    Serve forest cover tiles computed from Hansen GFC.
    Returns a PNG tile via redirect to GEE tile server.
    """
    try:
        forest = get_forest_mask_year(year)

        # Hansen forest is binary, visualize with subtle green palette
        vis_params = {
            'min': 0,
            'max': 1,
            'palette': ['#F9F8F4', '#E4EBDA', '#D4DDC7', '#C1CEB1'],
            'opacity': 0.7
        }

        map_id = forest.getMapId(vis_params)
        tile_url = f"https://earthengine.googleapis.com/map/{map_id['mapid']}/{{z}}/{{x}}/{{y}}?token={map_id['token']}"

        return RedirectResponse(url=tile_url.format(z=z, x=x, y=y))

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate tile: {str(e)}")


@app.get("/tiles/forest-loss/{z}/{x}/{y}.png")
async def forest_loss_tile(z: int, x: int, y: int, year: int = Query(2024, ge=2001, le=2024)):
    """
    Serve annual forest loss tiles from Hansen GFC.
    Shows loss for a specific year with MMU and persistence filter.
    """
    try:
        loss = get_annual_loss_mask(year)

        vis_params = {
            'min': 0,
            'max': 1,
            'palette': ['#fff3e0', '#ff9800', '#f44336', '#b71c1c'],
            'opacity': 0.8
        }

        map_id = loss.getMapId(vis_params)
        tile_url = f"https://earthengine.googleapis.com/map/{map_id['mapid']}/{{z}}/{{x}}/{{y}}?token={map_id['token']}"

        return RedirectResponse(url=tile_url.format(z=z, x=x, y=y))

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate loss tile: {str(e)}")


@app.get("/tiles/cost-surface/{z}/{x}/{y}.png")
async def cost_surface_tile(
    z: int, x: int, y: int,
    year: int = Query(2024, ge=2000, le=2024),
    infrastructure_type: str = Query("road", regex="^(road|rail)$")
):
    """
    Serve cost surface tiles for routing visualization.
    """
    try:
        from cost_surface import create_composite_cost_surface
        cost = create_composite_cost_surface(year)

        if infrastructure_type == "rail":
            from cost_surface import create_slope_cost_surface
            slope_cost = create_slope_cost_surface(max_slope_cost=15.0)
            cost = cost.add(slope_cost.multiply(0.5))

        vis_params = {
            'min': 1,
            'max': 50,
            'palette': ['#ffffb2', '#fecc5c', '#fd8d3c', '#f03b20', '#bd0026']
        }

        map_id = cost.getMapId(vis_params)
        tile_url = f"https://earthengine.googleapis.com/map/{map_id['mapid']}/{{z}}/{{x}}/{{y}}?token={map_id['token']}"

        return RedirectResponse(url=tile_url.format(z=z, x=x, y=y))

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate cost surface tile: {str(e)}")

# ============================================
# Static file serving for frontend
# ============================================
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

@app.get("/")
async def serve_frontend():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))

# ============================================
# Main
# ============================================
if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)