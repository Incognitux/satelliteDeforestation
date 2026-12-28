"""
ForestWatch — FastAPI Backend
Serves tile endpoints and API for the interactive map.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import math
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

import ee
import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from requests.adapters import HTTPAdapter

# Ensure repo root (tile_server) and scripts/ are importable regardless of cwd
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPTS_DIR = os.path.join(ROOT_DIR, "scripts")
for _path in (ROOT_DIR, SCRIPTS_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from accuracy_assessment import evaluate_accuracy_metrics
from change_detection import build_change_mask_image, detect_forest_change
from compliance import check_boundary_compliance
from cost_surface import create_composite_cost_surface, create_slope_cost_surface
import database as db_module
from database import (
    get_all_states,
    get_district_geometry,
    get_district_metrics_map,
    get_districts_for_state,
    get_metrics as get_cached_metrics,
    get_metrics_stats,
    get_state_geometry,
    upsert_districts_bulk,
    upsert_metrics,
    upsert_states_bulk,
)
from impact import assess_ecological_impact
from metrics import compute_metrics_for_geometry
from metrics_hansen import (
    DEFAULT_TREE_COVER_THRESHOLD,
    MIN_MAPPING_UNIT_HA,
    PERSISTENCE_YEARS,
    compute_forest_crossed_by_line_hansen,
    compute_metrics_hansen,
    export_cost_grid_for_routing,
    get_annual_loss_mask,
    get_canopy_cover_year,
    get_forest_mask_year,
)
from route import (
    compute_direct_route,
    compute_route_comparison,
    generate_alternative_routes_gee,
)
from route_local import (
    CostGrid,
    INFRASTRUCTURE_CONFIGS,
    ROUTE_PRESETS,
    compute_preset_routes,
    compute_route_grid_breakdown,
    compute_route_local,
    compute_tradeoff_sweep,
    create_cost_grid_from_gee,
    dijkstra_shortest_path,
    extract_forest_segments,
    find_knee_weight,
    get_routing_config,
    haversine_distance,
    path_to_coordinates,
    smooth_path,
)
from tile_server.cache import MapIdCache, default_tile_cache

logger = logging.getLogger("forestwatch.backend")

# ============================================
# Configuration
# ============================================
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
INDIA_CENTER = [83.0, 22.0]  # [lon, lat]

# Forest definition parameters (consistent with cost surface)
TREE_COVER_THRESHOLD = DEFAULT_TREE_COVER_THRESHOLD
# Corridor width for forest crossing calculation (meters)
FOREST_CORRIDOR_WIDTH_M = 2000

# Security & bounds limits
MAX_GEOJSON_BYTES = 500 * 1024  # 500 KB serialized limit
MAX_REQUEST_BODY_BYTES = 1_048_576  # 1 MiB global HTTP request body cap
MAX_JOBS = 500
MAX_PENDING_METRICS_JOBS = 32
JOB_TTL_SECONDS = 3600

_GEE_TILE_URL_PREFIX = "https://earthengine.googleapis.com/"
_TOKEN_PARAM_RE = re.compile(r"([?&]token=)[^&\s]+", re.IGNORECASE)
_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com; "
    "img-src 'self' data: https://*.tile.openstreetmap.fr; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

_DEFAULT_CORS = "http://localhost:8000,http://127.0.0.1:8000"
CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("FORESTWATCH_CORS_ORIGINS", _DEFAULT_CORS).split(",")
    if origin.strip()
]

# Pooled HTTP session for server-side GEE tile fetching (never expose GEE tokens)
_http_session = requests.Session()
_http_adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64)
_http_session.mount("https://", _http_adapter)
_http_session.mount("http://", _http_adapter)

# ============================================
# Lazy / Resilient Earth Engine Initialization
# ============================================
_ee_lock = threading.RLock()
_ee_initialized = False


def init_ee(raise_on_error: bool = True) -> bool:
    """Initialize Earth Engine from EE_PROJECT env var without leaking secrets."""
    global _ee_initialized
    with _ee_lock:
        if _ee_initialized:
            return True
        project = os.environ.get("EE_PROJECT", "").strip()
        if not project:
            msg = (
                "EE_PROJECT environment variable is not set; "
                "Earth Engine cannot be initialized."
            )
            logger.warning(msg)
            if raise_on_error:
                raise RuntimeError(msg)
            return False
        try:
            ee.Initialize(project=project)
            _ee_initialized = True
            logger.info("Earth Engine initialized for configured project.")
            return True
        except Exception:
            _ee_initialized = False
            logger.exception("Earth Engine initialization failed.")
            if raise_on_error:
                raise RuntimeError("Earth Engine initialization failed.")
            return False


def ensure_ee_initialized() -> None:
    """Lazily initialize Earth Engine when a GEE-backed operation is requested."""
    if _ee_initialized:
        return
    init_ee(raise_on_error=True)


def _require_ee() -> None:
    """Ensure GEE is ready or raise sanitized HTTP 503."""
    try:
        ensure_ee_initialized()
    except RuntimeError:
        raise HTTPException(
            status_code=503,
            detail="Earth Engine service is currently unavailable.",
        )


# ============================================
# Thread-Safe Bounded Async Job Store
# ============================================
_jobs_lock = threading.RLock()
jobs: Dict[str, Dict[str, Any]] = {}
_active_metrics_job_ids: Set[str] = set()
job_executor = ThreadPoolExecutor(max_workers=4)


def _prune_jobs_locked(now: Optional[float] = None) -> None:
    """Evict expired (>3600s) and excess (>500) jobs while holding _jobs_lock."""
    ts = time.time() if now is None else now
    expired_ids = [
        jid
        for jid, info in jobs.items()
        if (ts - float(info.get("created_at", 0.0))) >= JOB_TTL_SECONDS
    ]
    for jid in expired_ids:
        jobs.pop(jid, None)

    while len(jobs) >= MAX_JOBS:
        oldest_id = min(jobs, key=lambda jid: float(jobs[jid].get("created_at", 0.0)))
        jobs.pop(oldest_id, None)


def _create_job(job_id: str, payload: Dict[str, Any]) -> None:
    with _jobs_lock:
        _prune_jobs_locked()
        jobs[job_id] = {
            "status": "pending",
            "created_at": time.time(),
            **payload,
        }


def _update_job(job_id: str, **updates: Any) -> None:
    with _jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(updates)


def _get_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _jobs_lock:
        _prune_jobs_locked()
        job = jobs.get(job_id)
        return dict(job) if job is not None else None


# ============================================
# Validation Helpers (Pure Python, No GEE)
# ============================================
_VALID_GEOJSON_GEOMETRY_TYPES = {
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
    "GeometryCollection",
}


def _validate_finite_lon_lat(pt: Any, label: str = "coordinate") -> List[float]:
    """Validate a 2-element finite numeric [lon, lat] pair without bounds check."""
    if not isinstance(pt, (list, tuple)) or len(pt) != 2:
        raise ValueError(f"{label} must be a 2-element [lon, lat] coordinate.")
    lon_raw, lat_raw = pt[0], pt[1]
    if isinstance(lon_raw, bool) or isinstance(lat_raw, bool):
        raise ValueError(f"{label} coordinates must be numeric.")
    try:
        lon = float(lon_raw)
        lat = float(lat_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} coordinates must be numeric.") from exc
    if not (math.isfinite(lon) and math.isfinite(lat)):
        raise ValueError(f"{label} coordinates must be finite numbers.")
    return [lon, lat]


def _is_in_india_bounds(lon: float, lat: float) -> bool:
    """Return True if [lon, lat] lies inside INDIA_BOUNDS."""
    return (
        INDIA_BOUNDS[0] <= lon <= INDIA_BOUNDS[2]
        and INDIA_BOUNDS[1] <= lat <= INDIA_BOUNDS[3]
    )


def _validate_lon_lat(pt: Any, label: str = "coordinate") -> List[float]:
    """Validate a 2-element finite [lon, lat] pair inside India bounds."""
    lon, lat = _validate_finite_lon_lat(pt, label=label)
    if not _is_in_india_bounds(lon, lat):
        raise ValueError(f"{label} must fall within India bounds {INDIA_BOUNDS}.")
    return [lon, lat]


def _normalize_infrastructure_type(v: str) -> str:
    """Normalize infrastructure_type against INFRASTRUCTURE_CONFIGS."""
    norm = (v or "").strip().lower()
    if norm in ("rail", "railway"):
        return "rail"
    if norm in INFRASTRUCTURE_CONFIGS:
        return norm
    raise ValueError(
        "infrastructure_type must be 'road', 'rail', 'railway', 'pipeline', or 'transmission'."
    )


def _iter_coord_tuples(coords: Any, depth: int = 0) -> Iterator[Any]:
    """Yield [lon, lat] coordinate pairs from arbitrarily nested GeoJSON coordinate arrays."""
    if depth > 6:
        raise ValueError("GeoJSON coordinate nesting exceeds maximum depth.")
    if not isinstance(coords, (list, tuple)):
        raise ValueError("GeoJSON coordinates must be arrays.")
    if not coords:
        return
    first = coords[0]
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        if len(coords) < 2:
            raise ValueError("GeoJSON coordinate position must have at least [lon, lat].")
        yield coords[:2]
    else:
        for item in coords:
            yield from _iter_coord_tuples(item, depth + 1)


def _iter_geojson_coords(geojson: Any, depth: int = 0) -> Iterator[Any]:
    """Traverse a GeoJSON Geometry, Feature, or FeatureCollection yielding [lon, lat] pairs."""
    if depth > 8:
        raise ValueError("GeoJSON structure nesting exceeds maximum depth.")
    if not isinstance(geojson, dict):
        raise ValueError("GeoJSON payload must be a JSON object.")
    gtype = geojson.get("type")
    if gtype == "Feature":
        geom = geojson.get("geometry")
        if not isinstance(geom, dict):
            raise ValueError("GeoJSON Feature must contain a geometry object.")
        yield from _iter_geojson_coords(geom, depth + 1)
    elif gtype == "FeatureCollection":
        features = geojson.get("features")
        if not isinstance(features, list) or not features:
            raise ValueError("GeoJSON FeatureCollection must contain at least one feature.")
        for feat in features:
            yield from _iter_geojson_coords(feat, depth + 1)
    elif gtype == "GeometryCollection":
        geoms = geojson.get("geometries")
        if not isinstance(geoms, list) or not geoms:
            raise ValueError("GeoJSON GeometryCollection must contain at least one geometry.")
        for geom in geoms:
            yield from _iter_geojson_coords(geom, depth + 1)
    elif gtype in _VALID_GEOJSON_GEOMETRY_TYPES:
        if "coordinates" not in geojson:
            raise ValueError(f"GeoJSON {gtype} must contain 'coordinates'.")
        yield from _iter_coord_tuples(geojson["coordinates"])
    else:
        raise ValueError("Unsupported or missing GeoJSON type.")


def _check_serialized_size(obj: Any, label: str = "GeoJSON") -> None:
    """Reject serialized JSON payloads exceeding MAX_GEOJSON_BYTES (500 KB)."""
    serialized = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(serialized) > MAX_GEOJSON_BYTES:
        raise ValueError(
            f"{label} payload exceeds maximum allowed size ({MAX_GEOJSON_BYTES} bytes)."
        )


def _validate_geojson_in_india(geojson: Any, label: str = "geometry") -> Dict[str, Any]:
    """Validate serialized size, GeoJSON structure, and India bounds without GEE calls."""
    if not isinstance(geojson, dict):
        raise ValueError(f"{label} must be a GeoJSON object.")
    _check_serialized_size(geojson, label=label)
    coord_count = 0
    for pair in _iter_geojson_coords(geojson):
        _validate_lon_lat(pair, label=label)
        coord_count += 1
    if coord_count == 0:
        raise ValueError(f"{label} must contain at least one coordinate.")
    return geojson


def _unwrap_geojson_geometry(geojson: Dict[str, Any]) -> Dict[str, Any]:
    """Extract Geometry dict when wrapped in a GeoJSON Feature."""
    if geojson.get("type") == "Feature":
        return geojson["geometry"]
    return geojson


# ============================================
# Background Metrics Job Runners
# ============================================
def _persist_named_metrics(
    region_type: Optional[str],
    region_name: Optional[str],
    state_name: Optional[str],
    year_start: int,
    year_end: int,
    metrics: Dict[str, Any],
    method: str,
    tree_cover_threshold: int,
) -> None:
    if not (region_type and region_name):
        return
    default_scale = 30 if method == "hansen_gfc" else 10
    upsert_metrics(
        region_type=region_type,
        region_name=region_name,
        year_start=year_start,
        year_end=year_end,
        scale_used=int(metrics.get("scaleUsed", default_scale)),
        metrics=metrics,
        state_name=state_name,
        method=method,
        tree_cover_threshold=tree_cover_threshold,
    )
    if region_type == "district":
        _invalidate_districts_payload_cache(state_name)
    elif region_type == "state":
        _invalidate_states_payload_cache()


def run_metrics_job(
    job_id: str,
    geometry: Dict[str, Any],
    year_start: int,
    year_end: int,
    region_type: Optional[str] = None,
    region_name: Optional[str] = None,
    state_name: Optional[str] = None,
    tree_cover_threshold: int = TREE_COVER_THRESHOLD,
) -> None:
    """Background task to compute metrics (Dynamic World)."""
    try:
        _update_job(job_id, status="running")
        ensure_ee_initialized()
        ee_geom = ee.Geometry(geometry)
        metrics = compute_metrics_for_geometry(ee_geom, year_start, year_end)
        _persist_named_metrics(
            region_type=region_type,
            region_name=region_name,
            state_name=state_name,
            year_start=year_start,
            year_end=year_end,
            metrics=metrics,
            method="dynamic_world",
            tree_cover_threshold=tree_cover_threshold,
        )
        _update_job(job_id, status="completed", result=metrics)
    except Exception:
        logger.exception("Dynamic World metrics job %s failed", job_id)
        _update_job(
            job_id,
            status="failed",
            error="Metrics computation failed. Please try again.",
        )
    finally:
        with _jobs_lock:
            _active_metrics_job_ids.discard(job_id)


def run_metrics_job_hansen(
    job_id: str,
    geometry: Dict[str, Any],
    year_start: int,
    year_end: int,
    tree_cover_threshold: int = DEFAULT_TREE_COVER_THRESHOLD,
    min_mapping_unit_ha: float = MIN_MAPPING_UNIT_HA,
    persistence_years: int = PERSISTENCE_YEARS,
    region_type: Optional[str] = None,
    region_name: Optional[str] = None,
    state_name: Optional[str] = None,
) -> None:
    """Background task to compute metrics using Hansen GFC."""
    try:
        _update_job(job_id, status="running")
        ensure_ee_initialized()
        ee_geom = ee.Geometry(geometry)
        metrics = compute_metrics_hansen(
            ee_geom,
            year_start=year_start,
            year_end=year_end,
            tree_cover_threshold=tree_cover_threshold,
            min_mapping_unit_ha=min_mapping_unit_ha,
            persistence_years=persistence_years,
        )
        _persist_named_metrics(
            region_type=region_type,
            region_name=region_name,
            state_name=state_name,
            year_start=year_start,
            year_end=year_end,
            metrics=metrics,
            method="hansen_gfc",
            tree_cover_threshold=tree_cover_threshold,
        )
        _update_job(job_id, status="completed", result=metrics)
    except Exception:
        logger.exception("Hansen metrics job %s failed", job_id)
        _update_job(
            job_id,
            status="failed",
            error="Metrics computation failed. Please try again.",
        )
    finally:
        with _jobs_lock:
            _active_metrics_job_ids.discard(job_id)


# ============================================
# FastAPI App, Lifespan & Middleware
# ============================================
@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(init_ee, False)
    try:
        yield
    finally:
        _http_session.close()
        job_executor.shutdown(wait=False)


class _PayloadTooLargeError(Exception):
    """Internal sentinel raised when streamed HTTP request body exceeds MAX_REQUEST_BODY_BYTES."""


class MaxRequestBodySizeMiddleware:
    """Reject HTTP requests whose declared or streamed body exceeds max_bytes (HTTP 413)."""

    def __init__(self, app: Any, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(
        self,
        scope: Dict[str, Any],
        receive: Callable[[], Any],
        send: Callable[[Dict[str, Any]], Any],
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        raw_headers = scope.get("headers") or []
        cl_values = [v for k, v in raw_headers if k.lower() == b"content-length"]
        if len({v.strip() for v in cl_values}) > 1:
            resp = JSONResponse(
                status_code=400,
                content={"detail": "Conflicting Content-Length headers."},
            )
            await resp(scope, receive, send)
            return
        raw_cl = cl_values[0] if cl_values else None
        headers = {k.lower(): v for k, v in raw_headers}
        if raw_cl is not None:
            try:
                content_length = int(raw_cl.decode("ascii").strip())
            except ValueError:
                resp = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )
                await resp(scope, receive, send)
                return
            if content_length < 0:
                resp = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )
                await resp(scope, receive, send)
                return
            if content_length > self.max_bytes:
                resp = JSONResponse(
                    status_code=413,
                    content={
                        "detail": (
                            f"Request body exceeds maximum allowed size ({self.max_bytes} bytes)."
                        )
                    },
                )
                await resp(scope, receive, send)
                return

        method = str(scope.get("method", "GET")).upper()
        has_te = b"transfer-encoding" in headers
        active_receive: Callable[[], Any] = receive

        if raw_cl is None and (method in ("POST", "PUT", "PATCH") or has_te):
            buffered_messages: List[Dict[str, Any]] = []
            streamed_bytes = 0
            while True:
                msg = await receive()
                if msg.get("type") != "http.request":
                    buffered_messages.append(msg)
                    break
                chunk = msg.get("body") or b""
                streamed_bytes += len(chunk)
                if streamed_bytes > self.max_bytes:
                    resp = JSONResponse(
                        status_code=413,
                        content={
                            "detail": (
                                f"Request body exceeds maximum allowed size "
                                f"({self.max_bytes} bytes)."
                            )
                        },
                    )
                    await resp(scope, receive, send)
                    return
                buffered_messages.append(msg)
                if not msg.get("more_body", False):
                    break

            msg_iter = iter(buffered_messages)

            async def replay_receive() -> Dict[str, Any]:
                try:
                    return next(msg_iter)
                except StopIteration:
                    return await receive()

            active_receive = replay_receive
        else:
            received_bytes = 0

            async def limited_receive() -> Dict[str, Any]:
                nonlocal received_bytes
                msg = await receive()
                if msg.get("type") == "http.request":
                    chunk = msg.get("body") or b""
                    received_bytes += len(chunk)
                    if received_bytes > self.max_bytes:
                        raise _PayloadTooLargeError()
                return msg

            active_receive = limited_receive

        response_started = False

        async def guarded_send(message: Dict[str, Any]) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, active_receive, guarded_send)
        except _PayloadTooLargeError:
            if response_started:
                raise
            resp = JSONResponse(
                status_code=413,
                content={
                    "detail": (
                        f"Request body exceeds maximum allowed size ({self.max_bytes} bytes)."
                    )
                },
            )
            await resp(scope, receive, send)


app = FastAPI(
    title="ForestWatch API",
    description="Backend for India forest cover monitoring and eco-friendly routing",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(MaxRequestBodySizeMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Callable[[Request], Any]) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = _CSP_POLICY
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


# ============================================
# Pydantic Models
# ============================================
class RouteRequest(BaseModel):
    start: List[float]
    end: List[float]
    infrastructure_type: str = "road"
    use_local_routing: bool = True
    preset: Optional[str] = None
    forest_weight: Optional[float] = Field(default=None, ge=0.0, le=1000.0)
    buffer_km: Optional[float] = Field(default=None, ge=1.0, le=50.0)
    routing_scale: int = Field(default=100, ge=30, le=2000)

    @field_validator("start")
    @classmethod
    def validate_start(cls, v: List[float]) -> List[float]:
        return _validate_lon_lat(v, label="start")

    @field_validator("end")
    @classmethod
    def validate_end(cls, v: List[float]) -> List[float]:
        return _validate_lon_lat(v, label="end")

    @field_validator("infrastructure_type")
    @classmethod
    def normalize_infrastructure_type(cls, v: str) -> str:
        return _normalize_infrastructure_type(v)

    @field_validator("preset")
    @classmethod
    def validate_preset(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().lower()
        if norm not in ROUTE_PRESETS:
            raise ValueError(f"preset must be one of {sorted(ROUTE_PRESETS.keys())}.")
        return norm


class RouteCompareRequest(BaseModel):
    start: List[float]
    end: List[float]
    infrastructure_type: str = "road"
    buffer_km: Optional[float] = Field(default=None, ge=1.0, le=50.0)
    routing_scale: int = Field(default=100, ge=30, le=2000)
    auto_knee: bool = True
    include_alternatives: bool = False

    @field_validator("start")
    @classmethod
    def validate_start(cls, v: List[float]) -> List[float]:
        return _validate_finite_lon_lat(v, label="start")

    @field_validator("end")
    @classmethod
    def validate_end(cls, v: List[float]) -> List[float]:
        return _validate_finite_lon_lat(v, label="end")

    @field_validator("infrastructure_type")
    @classmethod
    def normalize_infrastructure_type(cls, v: str) -> str:
        return _normalize_infrastructure_type(v)


class RouteTradeoffRequest(BaseModel):
    start: List[float]
    end: List[float]
    infrastructure_type: str = "road"
    buffer_km: Optional[float] = Field(default=None, ge=1.0, le=50.0)
    routing_scale: int = Field(default=100, ge=30, le=2000)
    weights: Optional[List[float]] = Field(default=None, max_length=20)

    @field_validator("start")
    @classmethod
    def validate_start(cls, v: List[float]) -> List[float]:
        return _validate_finite_lon_lat(v, label="start")

    @field_validator("end")
    @classmethod
    def validate_end(cls, v: List[float]) -> List[float]:
        return _validate_finite_lon_lat(v, label="end")

    @field_validator("infrastructure_type")
    @classmethod
    def normalize_infrastructure_type(cls, v: str) -> str:
        return _normalize_infrastructure_type(v)

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        if v is None:
            return None
        if not v or len(v) > 20:
            raise ValueError("weights must contain between 1 and 20 values.")
        cleaned: List[float] = []
        for idx, item in enumerate(v):
            if isinstance(item, bool):
                raise ValueError(f"weights[{idx}] must be numeric.")
            val = float(item)
            if not math.isfinite(val) or val < 0.0 or val > 1000.0:
                raise ValueError(f"weights[{idx}] must be finite and within [0.0, 1000.0].")
            cleaned.append(val)
        return cleaned


class MetricsRequest(BaseModel):
    geometry: Optional[Dict[str, Any]] = None
    year_start: int = 2015
    year_end: int = 2024
    region_type: Optional[str] = None
    region_name: Optional[str] = Field(default=None, max_length=120)
    state_name: Optional[str] = Field(default=None, max_length=120)
    tree_cover_threshold: int = Field(default=DEFAULT_TREE_COVER_THRESHOLD, ge=0, le=100)
    min_mapping_unit_ha: float = Field(default=MIN_MAPPING_UNIT_HA, ge=0.09, le=100.0)
    persistence_years: int = Field(default=PERSISTENCE_YEARS, ge=0, le=10)
    use_hansen: bool = False

    @field_validator("geometry")
    @classmethod
    def validate_geometry(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="geometry")

    @field_validator("region_type")
    @classmethod
    def validate_region_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().lower()
        if norm not in ("state", "district"):
            raise ValueError("region_type must be 'state' or 'district'.")
        return norm

    @model_validator(mode="after")
    def validate_years_and_target(self) -> "MetricsRequest":
        if self.geometry is None and not (self.region_type and self.region_name):
            raise ValueError("Either geometry or region_type + region_name must be provided.")
        if self.use_hansen:
            self.year_start = max(2000, min(int(self.year_start), 2024))
            self.year_end = max(2000, min(int(self.year_end), 2024))
        else:
            self.year_start = max(2015, min(int(self.year_start), 2025))
            self.year_end = max(2015, min(int(self.year_end), 2025))
        if self.year_start > self.year_end:
            raise ValueError("year_start must be <= year_end.")
        return self


class ChangeRequest(BaseModel):
    geometry: Optional[Dict[str, Any]] = None
    region_type: Optional[str] = None
    region_name: Optional[str] = Field(default=None, max_length=120)
    state_name: Optional[str] = Field(default=None, max_length=120)
    year_before: int = Field(default=2019, ge=2015, le=2023)
    year_after: int = Field(default=2024, ge=2016, le=2024)
    tree_cover_threshold: int = Field(default=DEFAULT_TREE_COVER_THRESHOLD, ge=0, le=100)
    ndvi_drop_threshold: float = Field(default=0.3, ge=0.0, le=1.0)
    scale: int = Field(default=30, ge=10, le=500)
    max_features: int = Field(default=50, ge=1, le=200)

    @field_validator("geometry")
    @classmethod
    def validate_geometry(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="geometry")

    @field_validator("region_type")
    @classmethod
    def validate_region_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        norm = v.strip().lower()
        if norm not in ("state", "district"):
            raise ValueError("region_type must be 'state' or 'district'.")
        return norm

    @model_validator(mode="after")
    def validate_year_order(self) -> "ChangeRequest":
        if self.geometry is None and not (self.region_type and self.region_name):
            raise ValueError("Either geometry or region_type + region_name must be provided.")
        if self.region_type == "district" and not self.state_name:
            raise ValueError("state_name is required when region_type is 'district'.")
        if self.year_before >= self.year_after:
            raise ValueError("year_before must be strictly less than year_after.")
        return self


class ComplianceRequest(BaseModel):
    alignment_or_aoi: Dict[str, Any]
    approved_boundary: Optional[Dict[str, Any]] = None
    clearings_geometry: Optional[Dict[str, Any]] = None
    analysis_geometry: Optional[Dict[str, Any]] = None
    buffer_width_m: float = Field(default=1000.0, gt=0.0, le=50000.0)
    year_before: int = Field(default=2019, ge=2015, le=2023)
    year_after: int = Field(default=2024, ge=2016, le=2024)
    tree_cover_threshold: int = Field(default=DEFAULT_TREE_COVER_THRESHOLD, ge=0, le=100)
    ndvi_drop_threshold: float = Field(default=0.3, ge=0.0, le=1.0)
    scale: int = Field(default=30, ge=10, le=500)

    @field_validator("alignment_or_aoi")
    @classmethod
    def validate_alignment(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        return _validate_geojson_in_india(v, label="alignment_or_aoi")

    @field_validator("approved_boundary")
    @classmethod
    def validate_approved_boundary(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="approved_boundary")

    @field_validator("clearings_geometry")
    @classmethod
    def validate_clearings_geometry(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="clearings_geometry")

    @field_validator("analysis_geometry")
    @classmethod
    def validate_analysis_geometry(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="analysis_geometry")

    @model_validator(mode="after")
    def validate_year_order(self) -> "ComplianceRequest":
        if self.year_before >= self.year_after:
            raise ValueError("year_before must be strictly less than year_after.")
        return self


class ImpactRequest(BaseModel):
    aoi_geometry: Optional[Dict[str, Any]] = None
    route_coords: Optional[List[List[float]]] = Field(default=None, max_length=2000)
    year_before: int = Field(default=2019, ge=2000, le=2023)
    year_after: int = Field(default=2024, ge=2001, le=2024)
    corridor_width_m: float = Field(default=1000.0, gt=0.0, le=50000.0)
    tree_cover_threshold: int = Field(default=DEFAULT_TREE_COVER_THRESHOLD, ge=0, le=100)
    scale: int = Field(default=30, ge=10, le=500)

    @field_validator("aoi_geometry")
    @classmethod
    def validate_aoi(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is None:
            return None
        return _validate_geojson_in_india(v, label="aoi_geometry")

    @field_validator("route_coords")
    @classmethod
    def validate_route_coords(
        cls, v: Optional[List[List[float]]]
    ) -> Optional[List[List[float]]]:
        if v is None:
            return None
        if len(v) < 2:
            raise ValueError("route_coords must contain at least 2 [lon, lat] points.")
        if len(v) > 2000:
            raise ValueError("route_coords cannot exceed 2000 points.")
        return [_validate_lon_lat(pt, label="route_coords") for pt in v]

    @model_validator(mode="after")
    def validate_inputs(self) -> "ImpactRequest":
        if self.aoi_geometry is None and self.route_coords is None:
            raise ValueError("Either aoi_geometry or route_coords must be provided.")
        if self.year_before >= self.year_after:
            raise ValueError("year_before must be strictly less than year_after.")
        return self


class AccuracyRequest(BaseModel):
    reference_samples: Any = None
    predicted_labels: Optional[List[Any]] = Field(default=None, max_length=5000)
    year: int = Field(default=2024, ge=2000, le=2024)
    tree_cover_threshold: int = Field(default=DEFAULT_TREE_COVER_THRESHOLD, ge=0, le=100)
    label_property: str = Field(default="label", min_length=1, max_length=64)
    labels: Optional[List[Any]] = Field(default=None, max_length=5000)
    scale: int = Field(default=30, ge=10, le=500)

    @field_validator("label_property")
    @classmethod
    def validate_label_property(cls, v: str) -> str:
        if v == "predicted_label":
            raise ValueError("label_property cannot be 'predicted_label'.")
        return v

    @field_validator("reference_samples")
    @classmethod
    def validate_reference_samples(cls, v: Any) -> Any:
        if v is None:
            return None
        _check_serialized_size(v, label="reference_samples")
        if isinstance(v, dict):
            if not v:
                return v
            if v.get("type") != "FeatureCollection":
                raise ValueError("reference_samples object must be a GeoJSON FeatureCollection.")
            features = v.get("features")
            if not isinstance(features, list):
                raise ValueError("reference_samples FeatureCollection must contain a 'features' list.")
            if len(features) > 2000:
                raise ValueError("reference_samples cannot contain more than 2000 features.")
            if features:
                _validate_geojson_in_india(v, label="reference_samples")
        elif isinstance(v, list):
            if len(v) > 2000:
                raise ValueError("reference_samples cannot contain more than 2000 records.")
            for idx, item in enumerate(v):
                if isinstance(item, dict):
                    if "geometry" in item and item["geometry"] is not None:
                        _validate_geojson_in_india(item["geometry"], label=f"sample[{idx}]")
                    elif "lon" in item and "lat" in item:
                        _validate_lon_lat([item["lon"], item["lat"]], label=f"sample[{idx}]")
        return v


# ============================================
# Synchronous Helper Pipelines (run via to_thread)
# ============================================
_states_json_lock = threading.RLock()
_states_json_bytes: Optional[bytes] = None
_states_gzip_bytes: Optional[bytes] = None
_states_json_count: int = 0
_states_json_db_path: Optional[str] = None

_districts_payload_lock = threading.RLock()
_districts_payload_cache: Dict[Tuple[str, str], Tuple[bytes, bytes, int]] = {}


def _invalidate_states_payload_cache() -> None:
    global _states_json_bytes, _states_gzip_bytes, _states_json_count, _states_json_db_path
    with _states_json_lock:
        _states_json_bytes = None
        _states_gzip_bytes = None
        _states_json_count = 0
        _states_json_db_path = None


def _invalidate_districts_payload_cache(state_name: Optional[str] = None) -> None:
    with _districts_payload_lock:
        if state_name is None:
            _districts_payload_cache.clear()
        else:
            keys = [k for k in _districts_payload_cache if k[1] == state_name]
            for k in keys:
                _districts_payload_cache.pop(k, None)


def _load_states_geojson_payloads_sync() -> Tuple[bytes, bytes]:
    global _states_json_bytes, _states_gzip_bytes, _states_json_count, _states_json_db_path
    db_path = db_module.DB_PATH
    rows = get_all_states()
    if rows:
        with _states_json_lock:
            if (
                _states_json_bytes is not None
                and _states_gzip_bytes is not None
                and _states_json_count == len(rows)
                and _states_json_db_path == db_path
            ):
                return _states_json_bytes, _states_gzip_bytes
        features = [
            {
                "type": "Feature",
                "geometry": (
                    json.loads(row["geometry"])
                    if isinstance(row["geometry"], str)
                    else row["geometry"]
                ),
                "properties": {
                    "ADM1_NAME": row["name"],
                    "ADM1_CODE": row.get("code") or "",
                },
            }
            for row in rows
        ]
        payload_bytes = json.dumps(
            {"type": "FeatureCollection", "features": features},
            separators=(",", ":"),
        ).encode("utf-8")
        gz_bytes = gzip.compress(payload_bytes, compresslevel=6)
        with _states_json_lock:
            _states_json_bytes = payload_bytes
            _states_gzip_bytes = gz_bytes
            _states_json_count = len(rows)
            _states_json_db_path = db_path
        return payload_bytes, gz_bytes

    _require_ee()
    gaul = ee.FeatureCollection("FAO/GAUL/2025/level1")
    india_states = gaul.filter(ee.Filter.eq("GAUL0_NAME", "India"))
    geojson = india_states.getInfo() or {}
    features = geojson.get("features", [])

    bulk_rows: List[Dict[str, Any]] = []
    clean_features: List[Dict[str, Any]] = []
    for feature in features:
        props = feature.get("properties") or {}
        name = props.get("GAUL1_NAME", "Unknown")
        code = str(props.get("GAUL1_CODE", ""))
        geom = feature.get("geometry")
        if geom:
            bulk_rows.append({"name": name, "code": code, "geometry": geom})
        clean_features.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "ADM1_NAME": name,
                    "ADM1_CODE": code,
                },
            }
        )

    if bulk_rows:
        upsert_states_bulk(bulk_rows)

    payload_bytes = json.dumps(
        {"type": "FeatureCollection", "features": clean_features},
        separators=(",", ":"),
    ).encode("utf-8")
    gz_bytes = gzip.compress(payload_bytes, compresslevel=6)
    with _states_json_lock:
        _states_json_bytes = payload_bytes
        _states_gzip_bytes = gz_bytes
        _states_json_count = len(bulk_rows)
        _states_json_db_path = db_path
    return payload_bytes, gz_bytes


def _load_states_geojson_bytes_sync() -> bytes:
    raw_bytes, _ = _load_states_geojson_payloads_sync()
    return raw_bytes


def _load_districts_geojson_payloads_sync(state: str) -> Tuple[bytes, bytes]:
    db_path = db_module.DB_PATH
    cache_key = (db_path, state)
    rows = get_districts_for_state(state)

    if rows:
        with _districts_payload_lock:
            cached_entry = _districts_payload_cache.get(cache_key)
            if cached_entry is not None and cached_entry[2] == len(rows):
                return cached_entry[0], cached_entry[1]

    if not rows:
        _require_ee()
        gaul = ee.FeatureCollection("FAO/GAUL/2025/level2")
        state_districts = gaul.filter(ee.Filter.eq("GAUL0_NAME", "India")).filter(
            ee.Filter.eq("GAUL1_NAME", state)
        )
        geojson = state_districts.getInfo() or {}
        gee_features = geojson.get("features", [])
        if not gee_features:
            raise HTTPException(status_code=404, detail="No districts found for the requested state.")

        bulk_rows: List[Dict[str, Any]] = []
        for feature in gee_features:
            props = feature.get("properties") or {}
            d_name = props.get("GAUL2_NAME", "Unknown")
            d_code = str(props.get("GAUL2_CODE", ""))
            geom = feature.get("geometry")
            if geom:
                bulk_rows.append(
                    {
                        "state_name": state,
                        "name": d_name,
                        "code": d_code,
                        "geometry": geom,
                    }
                )
        if bulk_rows:
            upsert_districts_bulk(bulk_rows)
            rows = get_districts_for_state(state)
            if not rows:
                rows = bulk_rows

    metrics_by_district = get_district_metrics_map(
        state_name=state,
        year_start=2015,
        year_end=2024,
        preferred_method="hansen_gfc",
        tree_cover_threshold=TREE_COVER_THRESHOLD,
    )

    features: List[Dict[str, Any]] = []
    for row in rows:
        d_name = row["name"]
        props: Dict[str, Any] = {
            "ADM2_NAME": d_name,
            "ADM1_NAME": state,
            "ADM2_CODE": row.get("code") or "",
        }
        cached_metrics = metrics_by_district.get(d_name)
        if cached_metrics is not None:
            if cached_metrics.get("forestAreaHa") is not None:
                props["forestAreaHa"] = cached_metrics["forestAreaHa"]
            if cached_metrics.get("forestCoverPct") is not None:
                props["forestCoverPct"] = cached_metrics["forestCoverPct"]

        geom = row["geometry"]
        if isinstance(geom, str):
            geom = json.loads(geom)

        features.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": props,
            }
        )

    payload_bytes = json.dumps(
        {"type": "FeatureCollection", "features": features},
        separators=(",", ":"),
    ).encode("utf-8")
    gz_bytes = gzip.compress(payload_bytes, compresslevel=6)
    with _districts_payload_lock:
        _districts_payload_cache[cache_key] = (payload_bytes, gz_bytes, len(rows))
    return payload_bytes, gz_bytes


def _load_districts_geojson_sync(state: str) -> Dict[str, Any]:
    raw_bytes, _ = _load_districts_geojson_payloads_sync(state)
    return json.loads(raw_bytes.decode("utf-8"))


_NO_PATH_DETAIL = (
    "No path found — try a wider search corridor or adjust infrastructure constraints."
)


class _CachingSampleRectResult:
    """In-request cache wrapper around GEE sampleRectangle result."""

    def __init__(self, rect_obj: Any, cache: Dict[str, Any]) -> None:
        self._rect_obj = rect_obj
        self._cache = cache

    def getInfo(self) -> Any:
        if "payload" not in self._cache:
            self._cache["payload"] = self._rect_obj.getInfo()
        return self._cache["payload"]


class _CachingSampleImageProxy:
    """In-request ee.Image proxy so sampleRectangle().getInfo() executes at most once."""

    def __init__(self, image: Any, cache: Optional[Dict[str, Any]] = None) -> None:
        self._image = image
        self._cache: Dict[str, Any] = cache if cache is not None else {}

    def toFloat(self) -> "_CachingSampleImageProxy":
        return _CachingSampleImageProxy(self._image.toFloat(), self._cache)

    def reduceResolution(self, *args: Any, **kwargs: Any) -> "_CachingSampleImageProxy":
        return _CachingSampleImageProxy(
            self._image.reduceResolution(*args, **kwargs), self._cache
        )

    def reproject(self, *args: Any, **kwargs: Any) -> "_CachingSampleImageProxy":
        return _CachingSampleImageProxy(
            self._image.reproject(*args, **kwargs), self._cache
        )

    def sampleRectangle(self, *args: Any, **kwargs: Any) -> _CachingSampleRectResult:
        return _CachingSampleRectResult(
            self._image.sampleRectangle(*args, **kwargs), self._cache
        )


def _resolve_buffer_km(
    start: List[float],
    end: List[float],
    buffer_km: Optional[float],
) -> float:
    """Resolve adaptive corridor half-width in km from explicit override or haversine span."""
    if buffer_km is not None:
        return float(buffer_km)
    dist_km = haversine_distance(start[1], start[0], end[1], end[0])
    return max(10.0, min(40.0, dist_km * 0.2))


def _assert_route_endpoints_valid(start: List[float], end: List[float]) -> None:
    """Enforce India bounds (HTTP 400) and non-identical endpoints (HTTP 422) for compare/tradeoff."""
    for label, pt in (("start", start), ("end", end)):
        if not _is_in_india_bounds(pt[0], pt[1]):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Point outside India bounds ({label}=[{pt[0]}, {pt[1]}]; "
                    f"expected lon in [{INDIA_BOUNDS[0]}, {INDIA_BOUNDS[2]}], "
                    f"lat in [{INDIA_BOUNDS[1]}, {INDIA_BOUNDS[3]}])."
                ),
            )
    if abs(start[0] - end[0]) < 1e-7 and abs(start[1] - end[1]) < 1e-7:
        raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL)


def _fetch_local_cost_grid(
    start: List[float],
    end: List[float],
    infrastructure_type: str,
    buffer_km: Optional[float],
    routing_scale: int,
    include_components: bool = True,
) -> Tuple[Dict[str, Any], CostGrid]:
    """Prepare GEE multi-band routing grid and pull it in one sampleRectangle call."""
    resolved_buffer_km = _resolve_buffer_km(start, end, buffer_km)
    cost_grid_data = export_cost_grid_for_routing(
        start=start,
        end=end,
        buffer_km=resolved_buffer_km,
        year=2024,
        tree_cover_threshold=TREE_COVER_THRESHOLD,
        infrastructure_type=infrastructure_type,
        routing_scale=routing_scale,
        include_slope=True,
        include_components=include_components,
    )
    cost_grid = create_cost_grid_from_gee(
        cost_grid_data["cost_image"],
        cost_grid_data["corridor_geometry"],
        scale=int(cost_grid_data["scale"]),
        bounds=cost_grid_data.get("bounds"),
        crs=cost_grid_data.get("crs", "EPSG:4326"),
    )
    return cost_grid_data, cost_grid


def _path_coords_distance_km(coords: List[List[float]]) -> float:
    """Compute geodesic polyline distance in km."""
    total = 0.0
    for idx in range(len(coords) - 1):
        total += haversine_distance(
            coords[idx][1], coords[idx][0],
            coords[idx + 1][1], coords[idx + 1][0],
        )
    return total


def _compute_route_sync(request: RouteRequest) -> Dict[str, Any]:
    _assert_route_endpoints_valid(request.start, request.end)
    _require_ee()
    direct = compute_direct_route(request.start, request.end)
    distance_km = float(direct["distanceKm"])
    buffer_km = (
        float(request.buffer_km)
        if request.buffer_km is not None
        else max(10.0, min(40.0, distance_km * 0.2))
    )
    local_fallback_reason: Optional[str] = None

    if request.use_local_routing:
        cost_grid_data = export_cost_grid_for_routing(
            start=request.start,
            end=request.end,
            buffer_km=buffer_km,
            year=2024,
            tree_cover_threshold=TREE_COVER_THRESHOLD,
            infrastructure_type=request.infrastructure_type,
            routing_scale=request.routing_scale,
            include_slope=True,
            include_components=True,
        )
        proxied_grid_data = {
            **cost_grid_data,
            "cost_image": _CachingSampleImageProxy(cost_grid_data["cost_image"]),
        }

        config = get_routing_config(
            infrastructure_type=request.infrastructure_type,
            preset=request.preset,
            forest_weight=request.forest_weight,
            resolution_m=int(cost_grid_data["scale"]),
            use_astar=True,
            diagonal_movement=True,
            enforce_max_gradient=True,
        )

        local_result = compute_route_local(proxied_grid_data, config, include_alternatives=True)
        local_method = local_result.get("method", "local_dijkstra")
        if local_result.get("fallback_reason"):
            local_fallback_reason = str(local_result["fallback_reason"])
            logger.warning(
                "Local routing fallback triggered: %s",
                _redact_tile_tokens(local_fallback_reason),
            )

        if local_method != "local_dijkstra_fallback":
            cost_grid = create_cost_grid_from_gee(
                proxied_grid_data["cost_image"],
                proxied_grid_data["corridor_geometry"],
                scale=int(proxied_grid_data["scale"]),
                bounds=proxied_grid_data.get("bounds"),
                crs=proxied_grid_data.get("crs", "EPSG:4326"),
            )

            # B1: Terrain+slope-only conventional least-cost baseline ("fastest"),
            # falling back to straight-line compute_direct_route only if terrain path fails.
            fastest_cfg = get_routing_config(
                infrastructure_type=request.infrastructure_type,
                preset="fastest",
                resolution_m=int(cost_grid_data["scale"]),
                use_astar=True,
                diagonal_movement=True,
                enforce_max_gradient=True,
            )
            start_px = cost_grid.world_to_pixel(request.start[0], request.start[1], clamp=True)
            end_px = cost_grid.world_to_pixel(request.end[0], request.end[1], clamp=True)
            fast_pixels, _ = dijkstra_shortest_path(cost_grid, start_px, end_px, fastest_cfg)
            if fast_pixels:
                fast_coords = smooth_path(
                    path_to_coordinates(fast_pixels, cost_grid),
                    grid=cost_grid,
                    config=fastest_cfg,
                )
                direct_geom: Dict[str, Any] = {
                    "type": "LineString",
                    "coordinates": fast_coords,
                }
                direct_dist = round(_path_coords_distance_km(fast_coords), 2)
                direct_baseline_type = "terrain_fastest"
            else:
                direct_geom = direct["geometry"]
                direct_dist = float(direct["distanceKm"])
                direct_baseline_type = "straight_line_fallback"

            direct_forest_ha = compute_forest_crossed_by_line_hansen(
                direct_geom["coordinates"],
                FOREST_CORRIDOR_WIDTH_M,
                2024,
                TREE_COVER_THRESHOLD,
            )
            eco_forest_ha = compute_forest_crossed_by_line_hansen(
                local_result["geometry"]["coordinates"],
                FOREST_CORRIDOR_WIDTH_M,
                2024,
                TREE_COVER_THRESHOLD,
            )

            eco_dist = float(local_result["distanceKm"])
            eco_geom = local_result["geometry"]
            if eco_forest_ha > direct_forest_ha or (direct_forest_ha == 0 and eco_dist > direct_dist):
                eco_geom = direct_geom
                eco_dist = direct_dist
                eco_forest_ha = direct_forest_ha

            eco_breakdown = compute_route_grid_breakdown(
                eco_geom["coordinates"],
                cost_grid,
                config,
            )
            forest_segments = extract_forest_segments(
                eco_geom["coordinates"],
                cost_grid,
                corridor_width_m=config.corridor_width_m,
            )

            direct_impact = direct_forest_ha / direct_dist if direct_dist > 0 else 0.0
            eco_impact = eco_forest_ha / eco_dist if eco_dist > 0 else 0.0
            savings_percent = (
                ((direct_forest_ha - eco_forest_ha) / direct_forest_ha * 100.0)
                if direct_forest_ha > 0
                else 0.0
            )

            alt_routes: List[Dict[str, Any]] = []
            for alt in local_result.get("alternativeRoutes", []):
                alt_coords = alt["geometry"]["coordinates"]
                alt_dist = float(alt.get("distanceKm") or 0.0)
                alt_forest_ha = compute_forest_crossed_by_line_hansen(
                    alt_coords,
                    FOREST_CORRIDOR_WIDTH_M,
                    2024,
                    TREE_COVER_THRESHOLD,
                )
                alt_impact = alt_forest_ha / alt_dist if alt_dist > 0 else 0.0
                alt_entry = dict(alt)
                alt_entry["forestCrossedHa"] = round(alt_forest_ha, 2)
                alt_entry["impactScore"] = round(alt_impact, 3)
                alt_routes.append(alt_entry)

            resolved_preset = (
                config.preset
                if config.preset is not None
                else ("custom" if request.forest_weight is not None else "balanced")
            )
            impact_components = eco_breakdown["impactComponents"]

            return {
                "ecoRoute": {
                    "geometry": eco_geom,
                    "distanceKm": eco_dist,
                    "forestCrossedHa": round(eco_forest_ha, 2),
                    "impactScore": round(eco_impact, 3),
                    "forestSegments": forest_segments,
                    "impactComponents": impact_components,
                    "preset": resolved_preset,
                },
                "alternativeRoutes": alt_routes,
                "directRoute": {
                    "geometry": direct_geom,
                    "distanceKm": direct_dist,
                    "forestCrossedHa": round(direct_forest_ha, 2),
                    "impactScore": round(direct_impact, 3),
                    "baselineType": direct_baseline_type,
                    "preset": "fastest",
                },
                "comparison": {
                    "eco": {
                        "distanceKm": eco_dist,
                        "forestCrossedHa": round(eco_forest_ha, 2),
                        "impactScore": round(eco_impact, 3),
                    },
                    "direct": {
                        "distanceKm": direct_dist,
                        "forestCrossedHa": round(direct_forest_ha, 2),
                        "impactScore": round(direct_impact, 3),
                    },
                    "savings": {
                        "forestHa": round(direct_forest_ha - eco_forest_ha, 2),
                        "percentReduction": round(savings_percent, 1),
                    },
                },
                "forestSegments": forest_segments,
                "impactComponents": impact_components,
                "preset": resolved_preset,
                "method": local_method,
            }

    result = generate_alternative_routes_gee(
        start=request.start,
        end=request.end,
        corridor_width_m=FOREST_CORRIDOR_WIDTH_M,
        year=2024,
        infrastructure_type=request.infrastructure_type,
        tree_cover_threshold=TREE_COVER_THRESHOLD,
    )
    empty_segments: Dict[str, Any] = {"type": "FeatureCollection", "features": []}
    result.setdefault("forestSegments", empty_segments)
    result.setdefault("impactComponents", {})
    result.setdefault("preset", request.preset or "balanced")
    if local_fallback_reason is not None:
        logger.warning(
            "Local routing fell back to GEE detour comparison: %s",
            _redact_tile_tokens(local_fallback_reason),
        )
        result["method"] = "local_dijkstra_fallback"
        result["fallback_reason"] = "Local cost grid routing fell back to GEE detour comparison."
    else:
        result["method"] = "gee_detour_hansen"
    return result


def _build_compare_summary_entry(route_obj: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "distanceKm": route_obj["distanceKm"],
        "forestCrossedHa": route_obj["forestCrossedHa"],
        "impactScore": route_obj["impactScore"],
        "protectedCrossedHa": route_obj.get("protectedCrossedHa", 0.0),
        "waterCrossings": route_obj.get("waterCrossings", 0),
        "meanSlopeDeg": route_obj.get("meanSlopeDeg", 0.0),
    }


def _build_savings_vs_fastest(route_obj: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "extraKm": route_obj.get("extraKmVsFastest", 0.0),
        "extraPct": route_obj.get("extraPctVsFastest", 0.0),
        "forestSavedHa": route_obj.get("forestSavedHaVsFastest", 0.0),
        "forestReductionPct": route_obj.get("forestReductionPctVsFastest", 0.0),
    }


def _build_gee_compare_fallback(request: RouteCompareRequest) -> Dict[str, Any]:
    """Construct a compare-shaped response using GEE detour routing when local grid fails."""
    gee_res = generate_alternative_routes_gee(
        start=request.start,
        end=request.end,
        corridor_width_m=FOREST_CORRIDOR_WIDTH_M,
        year=2024,
        infrastructure_type=request.infrastructure_type,
        tree_cover_threshold=TREE_COVER_THRESHOLD,
    )
    empty_segments: Dict[str, Any] = {"type": "FeatureCollection", "features": []}
    direct_r = gee_res["directRoute"]
    eco_r = gee_res["ecoRoute"]
    alts = gee_res.get("alternativeRoutes") or []
    green_r = alts[0] if alts else eco_r

    def _to_preset_entry(src: Dict[str, Any], preset_name: str, fast_ref: Dict[str, Any]) -> Dict[str, Any]:
        d_km = float(src.get("distanceKm") or 0.0)
        f_ha = float(src.get("forestCrossedHa") or 0.0)
        fast_d = float(fast_ref.get("distanceKm") or 0.0)
        fast_f = float(fast_ref.get("forestCrossedHa") or 0.0)
        extra_km = d_km - fast_d
        extra_pct = (extra_km / fast_d * 100.0) if fast_d > 0 else 0.0
        saved_ha = fast_f - f_ha
        red_pct = (saved_ha / fast_f * 100.0) if fast_f > 0 else 0.0
        return {
            "preset": preset_name,
            "label": ROUTE_PRESETS[preset_name]["label"],
            "geometry": src["geometry"],
            "distanceKm": round(d_km, 2),
            "forestCrossedHa": round(f_ha, 2),
            "protectedCrossedHa": 0.0,
            "waterCrossings": 0,
            "meanSlopeDeg": 0.0,
            "slopePenalty": 0.0,
            "impactScore": float(src.get("impactScore") or 0.0),
            "impactComponents": {
                "forestHa": round(f_ha, 2),
                "protectedHa": 0.0,
                "waterCrossings": 0,
                "meanSlopeDeg": 0.0,
                "slopePenalty": 0.0,
                "distanceKm": round(d_km, 2),
                "weights": {"forest": 1.0, "protected": 2.0, "waterCrossing": 5.0, "slope": 1.0},
                "formula": "(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm",
            },
            "forestSegments": empty_segments,
            "extraKmVsFastest": round(extra_km, 2),
            "extraPctVsFastest": round(extra_pct, 1),
            "forestSavedHaVsFastest": round(saved_ha, 2),
            "forestReductionPctVsFastest": round(red_pct, 1),
        }

    fastest_entry = _to_preset_entry(direct_r, "fastest", direct_r)
    balanced_entry = _to_preset_entry(eco_r, "balanced", direct_r)
    greenest_entry = _to_preset_entry(green_r, "greenest", direct_r)
    default_balanced_w = float(ROUTE_PRESETS["balanced"]["forest_weight"])

    return {
        "fastest": fastest_entry,
        "balanced": balanced_entry,
        "greenest": greenest_entry,
        "comparison": {
            "fastest": _build_compare_summary_entry(fastest_entry),
            "balanced": _build_compare_summary_entry(balanced_entry),
            "greenest": _build_compare_summary_entry(greenest_entry),
            "savings": {
                "balancedVsFastest": _build_savings_vs_fastest(balanced_entry),
                "greenestVsFastest": _build_savings_vs_fastest(greenest_entry),
            },
        },
        "kneeWeight": default_balanced_w,
        "tradeoffSweep": [],
        "infrastructureType": request.infrastructure_type,
        "presetMetadata": {
            k: {
                "label": v["label"],
                "forestWeight": v["forest_weight"],
                "ignoreEcology": v["ignore_ecology"],
            }
            for k, v in ROUTE_PRESETS.items()
        },
        "method": "gee_detour_fallback",
        "fallback_reason": "Local cost grid routing fell back to GEE detour comparison.",
    }


def _compute_route_compare_sync(request: RouteCompareRequest) -> Dict[str, Any]:
    _assert_route_endpoints_valid(request.start, request.end)
    _require_ee()

    try:
        _, cost_grid = _fetch_local_cost_grid(
            start=request.start,
            end=request.end,
            infrastructure_type=request.infrastructure_type,
            buffer_km=request.buffer_km,
            routing_scale=request.routing_scale,
            include_components=True,
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Local grid fetch failed for /api/route/compare; attempting GEE fallback.")
        try:
            return _build_gee_compare_fallback(request)
        except HTTPException:
            raise
        except Exception:
            logger.exception("GEE compare fallback also failed.")
            raise HTTPException(
                status_code=500,
                detail="Failed to compare routes. Please try again.",
            )

    try:
        presets = compute_preset_routes(
            cost_grid,
            request.start,
            request.end,
            infrastructure_type=request.infrastructure_type,
            auto_knee=request.auto_knee,
            include_alternatives=request.include_alternatives,
            include_forest_segments=True,
        )
    except ValueError as exc:
        if "No path found" in str(exc):
            raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL) from exc
        logger.exception("Invalid route compare parameters")
        raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL) from exc
    except Exception:
        logger.exception("Preset route comparison failed unexpectedly.")
        raise HTTPException(
            status_code=500,
            detail="Failed to compare routes. Please try again.",
        )

    return {
        "fastest": presets["fastest"],
        "balanced": presets["balanced"],
        "greenest": presets["greenest"],
        "comparison": {
            "fastest": _build_compare_summary_entry(presets["fastest"]),
            "balanced": _build_compare_summary_entry(presets["balanced"]),
            "greenest": _build_compare_summary_entry(presets["greenest"]),
            "savings": {
                "balancedVsFastest": _build_savings_vs_fastest(presets["balanced"]),
                "greenestVsFastest": _build_savings_vs_fastest(presets["greenest"]),
            },
        },
        "kneeWeight": presets["kneeWeight"],
        "tradeoffSweep": presets["tradeoffSweep"],
        "infrastructureType": presets["infrastructureType"],
        "presetMetadata": presets["presetMetadata"],
        "method": "local_dijkstra_compare",
    }


def _compute_route_tradeoff_sync(request: RouteTradeoffRequest) -> Dict[str, Any]:
    _assert_route_endpoints_valid(request.start, request.end)
    _require_ee()

    try:
        cost_grid_data, cost_grid = _fetch_local_cost_grid(
            start=request.start,
            end=request.end,
            infrastructure_type=request.infrastructure_type,
            buffer_km=request.buffer_km,
            routing_scale=request.routing_scale,
            include_components=True,
        )
        base_cfg = get_routing_config(
            infrastructure_type=request.infrastructure_type,
            resolution_m=int(cost_grid_data["scale"]),
            use_astar=True,
            diagonal_movement=True,
            enforce_max_gradient=True,
        )
        raw_sweep = compute_tradeoff_sweep(
            cost_grid,
            request.start,
            request.end,
            base_cfg,
            weights=request.weights,
        )
        if not raw_sweep:
            raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL)
        knee_weight = find_knee_weight(raw_sweep)
        sweep = [
            {k: v for k, v in pt.items() if k != "path_coords"}
            for pt in raw_sweep
        ]
        return {
            "sweep": sweep,
            "kneeWeight": knee_weight,
            "infrastructureType": request.infrastructure_type,
            "method": "local_dijkstra_sweep",
        }
    except HTTPException:
        raise
    except ValueError as exc:
        if "No path found" in str(exc) or "invalid" in str(exc).lower():
            raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL) from exc
        logger.exception("Route tradeoff sweep validation error")
        raise HTTPException(status_code=422, detail=_NO_PATH_DETAIL) from exc
    except Exception:
        logger.exception("Route tradeoff sweep failed unexpectedly.")
        raise HTTPException(
            status_code=500,
            detail="Failed to compute route tradeoff sweep. Please try again.",
        )


def _compute_route_with_fallback_sync(request: RouteRequest) -> Dict[str, Any]:
    try:
        return _compute_route_sync(request)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Primary route computation failed; attempting GEE detour fallback.")
        try:
            _require_ee()
            result = compute_route_comparison(
                start=request.start,
                end=request.end,
                corridor_width_m=1000,
                year=2024,
                cost_weights=None,
                infrastructure_type=request.infrastructure_type,
            )
            result.setdefault("alternativeRoutes", [])
            result["method"] = "gee_detour_fallback"
            result["fallback_reason"] = "Primary routing fell back to GEE detour comparison."
            return result
        except HTTPException:
            raise
        except Exception:
            logger.exception("Fallback route computation also failed.")
            raise HTTPException(
                status_code=500,
                detail="Failed to generate route. Please try again.",
            )


def _redact_tile_tokens(text: str) -> str:
    """Redact any ?token=... or &token=... query parameter from URLs or error text."""
    return _TOKEN_PARAM_RE.sub(r"\1[REDACTED]", text)


def _fetch_tile_png_sync(
    layer: str,
    z: int,
    x: int,
    y: int,
    image_factory: Callable[[], ee.Image],
    vis_params: Dict[str, Any],
    **cache_params: Any,
) -> bytes:
    """Fetch PNG tile bytes via MapIdCache (45m TTL) + TileByteCache + pooled requests.Session."""
    def _get_tile_response(url: str) -> requests.Response:
        if not url.startswith(_GEE_TILE_URL_PREFIX):
            raise RuntimeError("Invalid upstream tile URL host.")
        return _http_session.get(url, timeout=15, allow_redirects=False)

    def _load_tile_bytes() -> bytes:
        _require_ee()
        map_info = default_tile_cache.get_or_set_map_id(
            layer,
            factory=lambda: image_factory().getMapId(vis_params),
            **cache_params,
        )
        tile_url = MapIdCache.format_tile_url(map_info, z, x, y)
        try:
            resp = _get_tile_response(tile_url)
            if resp.status_code in (401, 403):
                default_tile_cache.map_ids.invalidate_layer(layer, **cache_params)
                map_info = default_tile_cache.get_or_set_map_id(
                    layer,
                    factory=lambda: image_factory().getMapId(vis_params),
                    **cache_params,
                )
                tile_url = MapIdCache.format_tile_url(map_info, z, x, y)
                resp = _get_tile_response(tile_url)
            if 300 <= resp.status_code < 400:
                raise RuntimeError("Upstream tile redirect rejected.")
            resp.raise_for_status()
            return resp.content
        except requests.RequestException as exc:
            sanitized_err = _redact_tile_tokens(str(exc))
            logger.warning(
                "Upstream tile fetch failed for %s z=%s x=%s y=%s: %s",
                layer,
                z,
                x,
                y,
                sanitized_err,
            )
            raise RuntimeError(f"Upstream tile fetch failed: {sanitized_err}") from None

    return default_tile_cache.get_or_set_tile(
        layer,
        z,
        x,
        y,
        factory=_load_tile_bytes,
        **cache_params,
    )


def _validate_tile_xyz(z: int, x: int, y: int) -> None:
    if z < 0 or z > 18:
        raise HTTPException(
            status_code=400,
            detail="Tile zoom level must be between 0 and 18.",
        )
    limit = 1 << z
    if x < 0 or x >= limit or y < 0 or y >= limit:
        raise HTTPException(
            status_code=400,
            detail="Tile coordinates are out of range for the requested zoom level.",
        )
    lon_west = (x / limit) * 360.0 - 180.0
    lon_east = ((x + 1) / limit) * 360.0 - 180.0
    lat_north = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / limit))))
    lat_south = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (y + 1) / limit))))
    overlaps_india = (
        lon_east >= INDIA_BOUNDS[0]
        and lon_west <= INDIA_BOUNDS[2]
        and lat_north >= INDIA_BOUNDS[1]
        and lat_south <= INDIA_BOUNDS[3]
    )
    if not overlaps_india:
        raise HTTPException(
            status_code=400,
            detail="Tile coordinates fall outside India bounds.",
        )


# ============================================
# API Endpoints
# ============================================
@app.get("/health")
async def health_check() -> Dict[str, Any]:
    """Health check endpoint."""
    return {
        "status": "ok",
        "service": "ForestWatch API",
        "ee_initialized": _ee_initialized,
    }


@app.get("/api/cache/stats")
async def get_cache_stats() -> JSONResponse:
    """Get database and tile cache statistics."""
    try:
        db_stats = await asyncio.to_thread(get_metrics_stats)
        payload = {
            **db_stats,
            "tileCache": default_tile_cache.stats(),
        }
        return JSONResponse(content=payload)
    except Exception:
        logger.exception("Failed to get cache stats")
        raise HTTPException(status_code=500, detail="Failed to retrieve cache statistics.")


@app.get("/api/states")
async def get_states(request: Request) -> Response:
    """Return Indian state boundaries (DB-cached first, GAUL 2025 Level 1 fallback)."""
    try:
        raw_bytes, gz_bytes = await asyncio.to_thread(_load_states_geojson_payloads_sync)
        wants_gzip = "gzip" in request.headers.get("accept-encoding", "").lower()
        if wants_gzip:
            return Response(
                content=gz_bytes,
                media_type="application/json",
                headers={
                    "Content-Encoding": "gzip",
                    "Vary": "Accept-Encoding",
                    "Cache-Control": "public, max-age=3600",
                },
            )
        return Response(
            content=raw_bytes,
            media_type="application/json",
            headers={
                "Vary": "Accept-Encoding",
                "Cache-Control": "public, max-age=3600",
            },
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to load states")
        raise HTTPException(status_code=500, detail="Failed to load state boundaries.")


@app.get("/api/districts")
async def get_districts(
    request: Request,
    state: str = Query(..., min_length=1, max_length=120, description="State name (GAUL1_NAME)"),
) -> Response:
    """Return district boundaries for a state (DB-cached first, GAUL 2025 Level 2 fallback)."""
    state_name = state.strip()
    if not state_name:
        raise HTTPException(status_code=400, detail="State parameter cannot be empty.")
    try:
        raw_bytes, gz_bytes = await asyncio.to_thread(
            _load_districts_geojson_payloads_sync, state_name
        )
        wants_gzip = "gzip" in request.headers.get("accept-encoding", "").lower()
        if wants_gzip:
            return Response(
                content=gz_bytes,
                media_type="application/json",
                headers={
                    "Content-Encoding": "gzip",
                    "Vary": "Accept-Encoding",
                    "Cache-Control": "public, max-age=3600",
                },
            )
        return Response(
            content=raw_bytes,
            media_type="application/json",
            headers={
                "Vary": "Accept-Encoding",
                "Cache-Control": "public, max-age=3600",
            },
        )
    except HTTPException:
        raise
    except Exception:
        safe_state_name = state_name.replace("\r", " ").replace("\n", " ")
        logger.exception("Failed to load districts for state=%s", safe_state_name)
        raise HTTPException(status_code=500, detail="Failed to load district boundaries.")


@app.post("/api/metrics")
async def get_metrics(request: MetricsRequest) -> JSONResponse:
    """
    Compute forest metrics for a given geometry and year range.
    Checks SQLite cache first for named regions; falls back to async GEE job.
    """
    try:
        method_name = "hansen_gfc" if request.use_hansen else "dynamic_world"

        if request.region_type and request.region_name:
            cached = await asyncio.to_thread(
                get_cached_metrics,
                region_type=request.region_type,
                region_name=request.region_name,
                year_start=request.year_start,
                year_end=request.year_end,
                state_name=request.state_name,
                method=method_name,
                tree_cover_threshold=request.tree_cover_threshold,
            )
            if cached:
                return JSONResponse(content=cached)

        geom: Optional[Dict[str, Any]] = None
        if request.geometry is not None:
            geom = _unwrap_geojson_geometry(request.geometry)
        elif request.region_type == "state" and request.region_name:
            geom = await asyncio.to_thread(get_state_geometry, request.region_name)
        elif request.region_type == "district" and request.region_name and request.state_name:
            geom = await asyncio.to_thread(
                get_district_geometry, request.state_name, request.region_name
            )

        if geom is None:
            raise HTTPException(status_code=400, detail="Geometry could not be resolved.")

        await asyncio.to_thread(_require_ee)

        job_id = str(uuid.uuid4())
        with _jobs_lock:
            if len(_active_metrics_job_ids) >= MAX_PENDING_METRICS_JOBS:
                raise HTTPException(
                    status_code=503,
                    detail="Metrics service is busy; please retry shortly.",
                )
            _active_metrics_job_ids.add(job_id)
            _create_job(
                job_id,
                {
                    "year_start": request.year_start,
                    "year_end": request.year_end,
                    "region_type": request.region_type,
                    "region_name": request.region_name,
                },
            )

        try:
            if request.use_hansen:
                job_executor.submit(
                    run_metrics_job_hansen,
                    job_id,
                    geom,
                    request.year_start,
                    request.year_end,
                    request.tree_cover_threshold,
                    request.min_mapping_unit_ha,
                    request.persistence_years,
                    request.region_type,
                    request.region_name,
                    request.state_name,
                )
            else:
                job_executor.submit(
                    run_metrics_job,
                    job_id,
                    geom,
                    request.year_start,
                    request.year_end,
                    request.region_type,
                    request.region_name,
                    request.state_name,
                    request.tree_cover_threshold,
                )
        except Exception:
            with _jobs_lock:
                _active_metrics_job_ids.discard(job_id)
                jobs.pop(job_id, None)
            raise

        return JSONResponse(
            content={
                "job_id": job_id,
                "status": "pending",
                "message": "Metrics computation started. Poll /api/metrics/status/{job_id} for results.",
                "method": method_name,
            }
        )

    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to start metrics job")
        raise HTTPException(status_code=500, detail="Failed to start metrics computation.")


@app.get("/api/metrics/status/{job_id}")
async def get_metrics_status(job_id: uuid.UUID) -> JSONResponse:
    """Poll for metrics job status and results."""
    job_id_str = str(job_id)
    job = _get_job(job_id_str)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    return JSONResponse(
        content={
            "job_id": job_id_str,
            "status": job["status"],
            "result": job.get("result"),
            "error": job.get("error"),
        }
    )


@app.get("/api/metrics")
async def get_metrics_get(
    geometry: str = Query(..., description="GeoJSON geometry as JSON string"),
    year_start: int = Query(2015),
    year_end: int = Query(2024),
    use_hansen: bool = Query(True),
) -> JSONResponse:
    """GET version of metrics endpoint — synchronous for small geometries."""
    if len(geometry.encode("utf-8")) > MAX_GEOJSON_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"geometry payload exceeds maximum allowed size ({MAX_GEOJSON_BYTES} bytes).",
        )
    try:
        geom = json.loads(geometry)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid geometry JSON.")

    try:
        req = MetricsRequest(
            geometry=geom,
            year_start=year_start,
            year_end=year_end,
            use_hansen=use_hansen,
        )
    except ValidationError as exc:
        first_err = exc.errors()[0].get("msg", "Invalid metrics request.") if exc.errors() else "Invalid metrics request."
        raise HTTPException(status_code=400, detail=first_err)

    try:
        raw_geom = _unwrap_geojson_geometry(req.geometry)

        def _compute_sync() -> Dict[str, Any]:
            _require_ee()
            ee_geom = ee.Geometry(raw_geom)
            if req.use_hansen:
                return compute_metrics_hansen(
                    ee_geom,
                    year_start=req.year_start,
                    year_end=req.year_end,
                    tree_cover_threshold=req.tree_cover_threshold,
                    min_mapping_unit_ha=req.min_mapping_unit_ha,
                    persistence_years=req.persistence_years,
                )
            return compute_metrics_for_geometry(ee_geom, req.year_start, req.year_end)

        metrics = await asyncio.to_thread(_compute_sync)
        return JSONResponse(content=metrics)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to compute GET metrics")
        raise HTTPException(status_code=500, detail="Failed to compute forest metrics.")


@app.post("/api/route")
async def generate_route(request: RouteRequest) -> JSONResponse:
    """Generate eco-friendly and alternative routes between two points in India."""
    result = await asyncio.to_thread(_compute_route_with_fallback_sync, request)
    return JSONResponse(content=result)


@app.post("/api/route/compare")
async def compare_routes(request: RouteCompareRequest) -> JSONResponse:
    """Compare Fastest, Balanced, and Greenest preset routes in a single GEE grid fetch."""
    result = await asyncio.to_thread(_compute_route_compare_sync, request)
    return JSONResponse(content=result)


@app.post("/api/route/tradeoff")
async def route_tradeoff_sweep(request: RouteTradeoffRequest) -> JSONResponse:
    """Compute a forest-weight Pareto tradeoff sweep and knee weight for a corridor."""
    result = await asyncio.to_thread(_compute_route_tradeoff_sync, request)
    return JSONResponse(content=result)


_SAFE_VALIDATION_PREFIXES = (
    "Geometry must be within India bounds",
    "route_coords",
    "buffer_width_m",
    "corridor_width_m",
    "scale must be positive",
    "tree_cover_threshold",
    "ndvi_drop_threshold",
    "max_features",
    "year_before",
    "year_after",
    "year must be within",
    "Years must be within",
    "Either aoi_geometry or route_coords",
    "Either geometry or region_type",
    "reference_samples",
    "y_true and y_pred",
    "y_true (len=",
    "labels must be non-empty",
    "predicted_labels must be provided",
    "label_property",
    "Reference label ",
    "Predicted label ",
    "Feature at index ",
    "Sample at index ",
    "GeoJSON ",
    "alignment_or_aoi ",
    "approved_boundary ",
    "analysis_geometry ",
    "clearings_image_or_geom ",
)


def _safe_validation_detail(
    exc: Exception,
    default: str = "Invalid request parameters.",
) -> str:
    """Return an allowlisted validation message without reflecting unexpected internal errors."""
    msg = _redact_tile_tokens(str(exc)).strip()
    if msg and len(msg) <= 240 and msg.startswith(_SAFE_VALIDATION_PREFIXES):
        return msg
    return default


@app.post("/api/change")
async def detect_change(request: ChangeRequest) -> JSONResponse:
    """Detect forest cover clearings and linear/road-like patches between two years."""
    def _run() -> Dict[str, Any]:
        geom: Optional[Dict[str, Any]] = None
        if request.geometry is not None:
            geom = _unwrap_geojson_geometry(request.geometry)
        elif request.region_type == "state" and request.region_name:
            geom = get_state_geometry(request.region_name)
        elif request.region_type == "district" and request.region_name and request.state_name:
            geom = get_district_geometry(request.state_name, request.region_name)

        if geom is None:
            raise HTTPException(status_code=400, detail="Geometry could not be resolved.")

        _require_ee()
        return detect_forest_change(
            geometry=geom,
            year_before=request.year_before,
            year_after=request.year_after,
            tree_cover_threshold=request.tree_cover_threshold,
            ndvi_drop_threshold=request.ndvi_drop_threshold,
            scale=request.scale,
            max_features=request.max_features,
        )

    try:
        result = await asyncio.to_thread(_run)
        return JSONResponse(content=result)
    except HTTPException:
        raise
    except ValueError as exc:
        logger.warning("Validation error on /api/change: %s", _redact_tile_tokens(str(exc)))
        raise HTTPException(status_code=400, detail=_safe_validation_detail(exc))
    except Exception:
        logger.exception("Forest change detection failed")
        raise HTTPException(status_code=500, detail="Forest change detection failed.")


@app.post("/api/compliance")
async def check_compliance(request: ComplianceRequest) -> JSONResponse:
    """Compare detected clearings against an approved boundary or alignment buffer fallback."""
    def _run() -> Dict[str, Any]:
        _require_ee()
        if request.clearings_geometry is not None:
            clearings_input: Any = request.clearings_geometry
        else:
            if request.analysis_geometry is not None:
                eval_geom: Any = request.analysis_geometry
            else:
                align_ee = ee.Geometry(_unwrap_geojson_geometry(request.alignment_or_aoi))
                expanded = align_ee.buffer(max(float(request.buffer_width_m) * 2.0, 2000.0))
                if request.approved_boundary is not None:
                    approved_ee = ee.Geometry(_unwrap_geojson_geometry(request.approved_boundary))
                    eval_geom = approved_ee.union(expanded, maxError=request.scale)
                else:
                    eval_geom = expanded

            clearings_input = build_change_mask_image(
                geometry=eval_geom,
                year_before=request.year_before,
                year_after=request.year_after,
                tree_cover_threshold=request.tree_cover_threshold,
                ndvi_drop_threshold=request.ndvi_drop_threshold,
            )

        return check_boundary_compliance(
            clearings_image_or_geom=clearings_input,
            alignment_or_aoi=request.alignment_or_aoi,
            approved_boundary=request.approved_boundary,
            buffer_width_m=request.buffer_width_m,
            scale=request.scale,
            analysis_geometry=request.analysis_geometry,
        )

    try:
        result = await asyncio.to_thread(_run)
        return JSONResponse(content=result)
    except HTTPException:
        raise
    except ValueError as exc:
        logger.warning("Validation error on /api/compliance: %s", _redact_tile_tokens(str(exc)))
        raise HTTPException(status_code=400, detail=_safe_validation_detail(exc))
    except Exception:
        logger.exception("Boundary compliance screening failed")
        raise HTTPException(status_code=500, detail="Boundary compliance screening failed.")


@app.post("/api/impact")
async def assess_impact(request: ImpactRequest) -> JSONResponse:
    """Assess forest loss, landscape fragmentation, and protected-area/ecoregion crossings."""
    def _run() -> Dict[str, Any]:
        _require_ee()
        return assess_ecological_impact(
            aoi_geometry=request.aoi_geometry,
            year_before=request.year_before,
            year_after=request.year_after,
            route_coords=request.route_coords,
            corridor_width_m=request.corridor_width_m,
            tree_cover_threshold=request.tree_cover_threshold,
            scale=request.scale,
        )

    try:
        result = await asyncio.to_thread(_run)
        return JSONResponse(content=result)
    except HTTPException:
        raise
    except ValueError as exc:
        logger.warning("Validation error on /api/impact: %s", _redact_tile_tokens(str(exc)))
        raise HTTPException(status_code=400, detail=_safe_validation_detail(exc))
    except Exception:
        logger.exception("Ecological impact assessment failed")
        raise HTTPException(status_code=500, detail="Ecological impact assessment failed.")


@app.post("/api/accuracy")
async def evaluate_accuracy(request: AccuracyRequest) -> JSONResponse:
    """Compute confusion matrix & accuracy metrics against real reference samples."""
    samples = request.reference_samples
    is_empty = (
        samples is None
        or (isinstance(samples, (list, tuple)) and len(samples) == 0)
        or (
            isinstance(samples, dict)
            and (
                len(samples) == 0
                or (samples.get("type") == "FeatureCollection" and not samples.get("features"))
            )
        )
    )
    if is_empty:
        raise HTTPException(
            status_code=400,
            detail="reference_samples cannot be empty; real ground-truth reference samples are required.",
        )

    def _run() -> Dict[str, Any]:
        if request.predicted_labels is None:
            _require_ee()
        return evaluate_accuracy_metrics(
            reference_samples=samples,
            predicted_labels=request.predicted_labels,
            year=request.year,
            tree_cover_threshold=request.tree_cover_threshold,
            label_property=request.label_property,
            labels=request.labels,
            scale=request.scale,
        )

    try:
        result = await asyncio.to_thread(_run)
        return JSONResponse(content=result)
    except HTTPException:
        raise
    except (ValueError, TypeError) as exc:
        logger.warning("Validation error on /api/accuracy: %s", _redact_tile_tokens(str(exc)))
        raise HTTPException(status_code=400, detail=_safe_validation_detail(exc))
    except Exception:
        logger.exception("Accuracy assessment failed")
        raise HTTPException(status_code=500, detail="Accuracy assessment failed.")


# ============================================
# Tile Endpoints (Server-Side Proxy + Cache)
# ============================================
@app.get("/tiles/forest-cover/{z}/{x}/{y}.png")
async def forest_cover_tile(
    z: int = Path(..., ge=0, le=22),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
    year: int = Query(2024, ge=2000, le=2024),
) -> Response:
    """Serve forest cover PNG tiles proxied via TileServerCache (no raw GEE tokens exposed)."""
    _validate_tile_xyz(z, x, y)
    vis_params = {
        "min": 10,
        "max": 90,
        "palette": ["#c7e9c0", "#74c476", "#238b45", "#00441b"],
        "opacity": 0.72,
    }
    try:
        png_bytes = await asyncio.to_thread(
            _fetch_tile_png_sync,
            "forest-cover",
            z,
            x,
            y,
            lambda: get_canopy_cover_year(year, min_display_pct=10),
            vis_params,
            year=year,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to serve forest-cover tile z=%s x=%s y=%s", z, x, y)
        raise HTTPException(status_code=500, detail="Failed to generate forest cover tile.")


@app.get("/tiles/forest-loss/{z}/{x}/{y}.png")
async def forest_loss_tile(
    z: int = Path(..., ge=0, le=22),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
    year: int = Query(2024, ge=2001, le=2024),
) -> Response:
    """Serve annual forest loss PNG tiles proxied via TileServerCache."""
    _validate_tile_xyz(z, x, y)
    vis_params = {
        "min": 0,
        "max": 1,
        "palette": ["#d32f2f", "#b71c1c"],
        "opacity": 0.92,
    }
    try:
        png_bytes = await asyncio.to_thread(
            _fetch_tile_png_sync,
            "forest-loss",
            z,
            x,
            y,
            lambda: get_annual_loss_mask(year).selfMask(),
            vis_params,
            year=year,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to serve forest-loss tile z=%s x=%s y=%s", z, x, y)
        raise HTTPException(status_code=500, detail="Failed to generate forest loss tile.")


@app.get("/tiles/cost-surface/{z}/{x}/{y}.png")
async def cost_surface_tile(
    z: int = Path(..., ge=0, le=22),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
    year: int = Query(2024, ge=2000, le=2024),
    infrastructure_type: str = Query(
        "road",
        pattern="^(road|rail|railway|pipeline|transmission)$",
    ),
) -> Response:
    """Serve cost surface PNG tiles proxied via TileServerCache."""
    _validate_tile_xyz(z, x, y)
    infra = _normalize_infrastructure_type(infrastructure_type)
    vis_params = {
        "min": 1,
        "max": 50,
        "palette": ["#ffffb2", "#fecc5c", "#fd8d3c", "#f03b20", "#bd0026"],
    }

    def _build_cost() -> ee.Image:
        cost = create_composite_cost_surface(year)
        if infra == "rail":
            slope_cost = create_slope_cost_surface(max_slope_cost=15.0)
            cost = cost.add(slope_cost.multiply(0.5))
        return cost

    try:
        png_bytes = await asyncio.to_thread(
            _fetch_tile_png_sync,
            "cost-surface",
            z,
            x,
            y,
            _build_cost,
            vis_params,
            year=year,
            infrastructure_type=infra,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to serve cost-surface tile z=%s x=%s y=%s", z, x, y)
        raise HTTPException(status_code=500, detail="Failed to generate cost surface tile.")


# ============================================
# Static file serving for frontend
# ============================================
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/")
async def serve_frontend() -> FileResponse:
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


# ============================================
# Main
# ============================================
if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("FORESTWATCH_HOST", "127.0.0.1"),
        port=int(os.environ.get("FORESTWATCH_PORT", "8000")),
    )
