# Decisions Log

Records of all DECISION items from TASKS.md.

## D1. Boundary source for states and cities
- **Status**: Decided
- **Decision**: Use FAO GAUL level 1 for states, level 2 (districts) for "cities". Cities as separate layer not needed.
- **Dataset ID**: FAO/GAUL/2015/level1 (states), FAO/GAUL/2015/level2 (districts)
- **Year**: 2015 (latest available in GEE)
- **Notes**: GAUL level 2 = districts, used as proxy for cities. No separate city polygon dataset needed.

## D2. 10-year trend metric and dataset
- **Status**: Decided
- **Decision**: Annual forest loss (hectares) as primary metric, plus % cover change and total forest area.
- **Dataset ID**: GOOGLE/DYNAMICWORLD/V1 (10 m, 2015–present)
- **Year range**: 2015–2024 (10 years)
- **Metric**: Annual loss (ha), forest cover % per year, net change
- **Notes**: Dynamic World provides annual land cover classifications. Forest class = "trees". Use annual composites.

## D3. Web stack
- **Status**: Decided
- **Frontend**: Plain HTML/CSS/JS with Leaflet (lightweight, no build step)
- **Backend**: FastAPI (Python) serving tile endpoints and API
- **Hosting**: Local dev via uvicorn; production TBD (any Python-capable host)
- **GEE auth for web app**: Service account with `GOOGLE_APPLICATION_CREDENTIALS` + `EE_PROJECT` env vars
- **Notes**: Simple, reliable, no Node.js/build toolchain. Leaflet for map, Fetch API for backend calls.

## D4. ML approach for change/clearing detection
- **Status**: Decided
- **Approach**: NDVI thresholding (basic) for MVP. Classical ML (Random Forest) as upgrade path.
- **Runs fully in GEE**: Yes — NDVI and simple thresholds run in GEE.
- **Notes**: 
  - MVP: Sentinel-2 NDVI composite per year, threshold to detect forest loss.
  - Threshold: NDVI drop > 0.3 between years + NDVI < 0.3 in later year = potential clearing.
  - Accuracy target 80% to be validated with reference samples (task M2).
  - Deep learning (attention U-Net) deferred to post-MVP.

---

## D5. M3 — Forest Canopy Threshold & Cost Surface Standardization
- **Status**: Selected Default (Pending Team Sign-off)
- **Decision**: Standardize on a **`30%` tree canopy cover threshold** (`treecover2000 >= 30` AND `datamask == 1`) across all forest metrics, change detection, and routing cost surfaces.
- **Observed Alignment**:
  - Reconciled across the codebase: `DEFAULT_TREE_COVER_THRESHOLD = 30` in `scripts/metrics_hansen.py:34` now matches `TREE_COVER_THRESHOLD = DEFAULT_TREE_COVER_THRESHOLD` in `webmap/backend/main.py:86`, `scripts/metrics_hansen.py:66` (docstring), `scripts/cost_surface.py:38`, and `handoff.md`.
- **M3 Cost Surface Target**:
  - Replace binary forest cost (`1` vs `100`) with continuous canopy density + distance transform + terrain slope (`USGS/SRTMGL1_003`) + protected areas (`WCMC/WDPA/current/polygons`) + surface water/rivers (`JRC/GSW1_4/GlobalSurfaceWater`).
  - Preserve infrastructure-specific engineering constraints (`webmap/backend/main.py:912-913`, `tasks.md:42`): **road** (`max_gradient_deg = 30.0`, `corridor_width_m = 60.0`) vs **rail** (`max_gradient_deg = 2.0`, `corridor_width_m = 30.0`).

## D6. C1 — Default Reference Years & Case-Study Infrastructure
- **Status**: Selected Default (Pending Team Sign-off)
- **Reference Years**: **`2019` vs `2024`** baseline 5-year comparison window, user-configurable within Hansen GFC availability (`2000–2024`, matching `MetricsRequest` in `webmap/backend/main.py:510-511, 541-543`, and `ChangeRequest` `2015–2024` in `webmap/backend/main.py:554-555`).
- **Case-Study Infrastructure Default**: **`"road"`** as the default infrastructure type (matching `RouteRequest.infrastructure_type = "road"` in `webmap/backend/main.py:484` and `scripts/metrics_hansen.py:511`), with **`"rail"`** (also normalized from `"railway"` in `RouteRequest.normalize_infrastructure_type`) fully supported.

## D7. W1–W4 — Web Stack, GEE Authentication & Hosting
- **Status**: Selected Default (Pending Team Sign-off)
- **W1 (Frontend)**: Keep **Vanilla HTML/CSS/JS + Leaflet** (`webmap/frontend/index.html`, `app.js`, `style.css`, Leaflet loaded via CDN) for zero build latency and no Node.js toolchain requirement (extends D3).
- **W2 (Backend)**: Keep **FastAPI** (`webmap/backend/main.py`, served via `uvicorn`).
- **W3 (GEE Auth for Web App)**: Service account authentication via `GOOGLE_APPLICATION_CREDENTIALS` + `EE_PROJECT` environment variables (`EE_PROJECT` is **required** with no hardcoded fallback in `webmap/backend/main.py:121-130`; uninitialized GEE returns HTTP `503` via `_require_ee()`) for web/server deployments, with interactive OAuth (`python init.py` / `earthengine authenticate`) fallback for local development. Credentials must never be committed.
- **W4 (Hosting)**: Local development via `uvicorn` (`python -m webmap.backend.main`); production target is a containerized FastAPI service (e.g., Cloud Run or any Python container host) with static/CDN-compatible frontend assets.

## D8. D1 & T1 — Database Persistence & Persistent Tile Serving
- **Status**: Selected Default (Pending Team Sign-off)
- **D1 (Storage & Job State)**: Keep **SQLite in WAL mode** (`scripts/database.py:45-52`, `data/forestwatch.db`) + thread-safe bounded in-memory job cache (`_jobs_lock`, `jobs` dict, `MAX_JOBS = 500`, `JOB_TTL_SECONDS = 3600` in `webmap/backend/main.py:92-93, 162-206`) for low-latency local/single-node deployments, with a **PostgreSQL + PostGIS** schema and migration CLI (`database/schema.sql`, `scripts/db_migrate.py`) prepared for concurrent multi-worker access and spatial indexing.
- **T1 (Tile Serving)**: Proxy all `/tiles/*` PNG responses server-side via `TileServerCache` (`tile_server/cache.py`: 45-min `MapIdCache` with single-flight locking + 60-min `TileByteCache` + pooled `requests.Session` in `webmap/backend/main.py:1044-1082`) rather than redirecting browsers with raw GEE tokens, paired with a **COG exporter** (`scripts/export_tiles.py` for Cloud Storage + CDN pre-rendered tiles).

## D9. P1 — Python Version, Packaging, Linting & License
- **Status**: Selected Default (Pending Team Sign-off)
- **Python Version**: **`3.14`** pinned for CI and local `.venv` (`.github/workflows/ci.yml:16`; `notebooks/00_gee_check_output.ipynb` verified on Python `3.14.10`; minimum syntax compatibility `>=3.10` in `pyproject.toml:10`, `requirements.txt:1`).
- **Dependency Management**: **`pip`** with `requirements.txt` (core runtime) and `pyproject.toml` (package metadata + `[dev]` and `[web]` optional dependency groups).
- **Linter & Formatter**: **`ruff`** (`[tool.ruff]` in `pyproject.toml:46-48`, `line-length = 100`, `target-version = "py310"`).
- **License**: **MIT License**.

## D10. Reproducibility Pins (Datasets, Composites & Cloud Masking)
- **Status**: Selected Default (Pending Team Sign-off)
- **Primary Forest Cover & Loss**: `UMD/hansen/global_forest_change_2025_v1_13` (`scripts/metrics_hansen.py:27`) — 30 m resolution, `treecover2000 >= 30`, `datamask == 1`, `lossyear` bands `1–24` (`2001–2024`), minimum mapping unit `0.5 ha`, persistence `2` years (`scripts/metrics_hansen.py:34-36`).
- **Optical Imagery (Change Detection / Verification)**: `COPERNICUS/S2_SR_HARMONIZED` (`scripts/change_detection.py:32`, `notebooks/00_gee_check.ipynb`) — 10 m resolution, scene-level filter `CLOUDY_PIXEL_PERCENTAGE < 20`, pixel-level QA60/SCL cloud masking, annual median composite (`.median()`).
- **Terrain / Slope**: `USGS/SRTMGL1_003` (`scripts/cost_surface.py:183`, `scripts/metrics_hansen.py:29`) — 30 m SRTM GL1, `ee.Terrain.slope()`.
- **Protected Areas**: `WCMC/WDPA/current/polygons` (`scripts/cost_surface.py:131`, `scripts/impact.py:31`) — filtered to `PARENT_ISO == 'IND'`.
- **Surface Water / Rivers**: `JRC/GSW1_4/GlobalSurfaceWater` (`scripts/cost_surface.py:159`, `scripts/metrics_hansen.py:31`) — 30 m JRC Global Surface Water v1.4 for river/water barrier costing.
- **Administrative Boundaries**: `FAO/GAUL/2025/level1` (states, `GAUL0_NAME == 'India'`, `GAUL1_NAME`) and `FAO/GAUL/2025/level2` (districts, `GAUL2_NAME`) as implemented in `webmap/backend/main.py:754-816` (superseding the 2015 GAUL IDs recorded in D1). Note: India national boundary source for disputed regions remains pending team sign-off.
- **CRS & Area Standard**: `EPSG:4326` for GeoJSON exchange/export; areas computed in hectares (`ha`) using `ee.Image.pixelArea().divide(10000)` or geodesic `geometry.area() / 10000` (`scripts/metrics_hansen.py:259, 276`).