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
  - Reconciled across the codebase: `DEFAULT_TREE_COVER_THRESHOLD = 30` in `scripts/metrics_hansen.py` matches `TREE_COVER_THRESHOLD = DEFAULT_TREE_COVER_THRESHOLD` in `webmap/backend/main.py:103`, `scripts/cost_surface.py`, and `handoff.md`.
- **M3 Cost Surface Target**:
  - Replace binary forest cost (`1` vs `100`) with continuous canopy density + distance transform + terrain slope (`USGS/SRTMGL1_003`) + protected areas (`WCMC/WDPA/current/polygons`) + surface water/rivers (`JRC/GSW1_4/GlobalSurfaceWater`).
  - Preserve infrastructure-specific engineering constraints (`INFRASTRUCTURE_CONFIGS` in `scripts/route_local.py`, used by `webmap/backend/main.py`): **road** (`max_gradient_deg = 30.0`, `corridor_width_m = 60.0`), **rail** (`2.0°`, `30.0 m`), **pipeline** (`25.0°`, `20.0 m`), and **transmission** (`35.0°`, `40.0 m`).

## D6. C1 — Default Reference Years & Case-Study Infrastructure
- **Status**: Selected Default (Pending Team Sign-off)
- **Reference Years**: **`2019` vs `2024`** baseline 5-year comparison window, user-configurable within Hansen GFC availability (`2000–2024`, matching `MetricsRequest` in `webmap/backend/main.py:790`, and `ChangeRequest` `2015–2024` in `webmap/backend/main.py:834`).
- **Case-Study Infrastructure Default**: **`"road"`** as the default infrastructure type (matching `RouteRequest.infrastructure_type = "road"` in `webmap/backend/main.py:691` and `scripts/metrics_hansen.py`), with **`"rail"`** (also normalized from `"railway"`), **`"pipeline"`**, and **`"transmission"`** supported via `_normalize_infrastructure_type` (`webmap/backend/main.py:290`).

## D7. W1–W4 — Web Stack, GEE Authentication & Hosting
- **Status**: Selected Default (Pending Team Sign-off)
- **W1 (Frontend)**: Keep **Vanilla HTML/CSS/JS + Leaflet** (`webmap/frontend/index.html`, `app.js`, `style.css`, Leaflet loaded via CDN with SRI) for zero build latency and no Node.js toolchain requirement (extends D3).
- **W2 (Backend)**: Keep **FastAPI** (`webmap/backend/main.py`, served via `uvicorn`, defaulting bind host to `FORESTWATCH_HOST=127.0.0.1`).
- **W3 (GEE Auth for Web App)**: Service account authentication via `GOOGLE_APPLICATION_CREDENTIALS` + `EE_PROJECT` environment variables (`EE_PROJECT` is **required** with no hardcoded fallback in `webmap/backend/main.py:148-174`; uninitialized GEE returns HTTP `503` via `_require_ee()`) for web/server deployments, with interactive OAuth (`python init.py` / `earthengine authenticate`) fallback for local development. Credentials must never be committed.
- **W4 (Hosting)**: Local development via `uvicorn` (`python -m webmap.backend.main`); production target is a containerized FastAPI service (e.g., Cloud Run or any Python container host) with static/CDN-compatible frontend assets.

## D8. D1 & T1 — Database Persistence & Persistent Tile Serving
- **Status**: Selected Default (Pending Team Sign-off)
- **D1 (Storage & Job State)**: Keep **SQLite in WAL mode** (`scripts/database.py`, `data/forestwatch.db`) + thread-safe bounded in-memory job cache (`_jobs_lock`, `jobs` dict, `MAX_JOBS = 500`, `JOB_TTL_SECONDS = 3600`, `MAX_PENDING_METRICS_JOBS = 32` in `webmap/backend/main.py`) for low-latency local/single-node deployments, with a **PostgreSQL + PostGIS** schema and migration CLI (`database/schema.sql`, `scripts/db_migrate.py`) prepared for concurrent multi-worker access and spatial indexing.
- **T1 (Tile Serving)**: Proxy all `/tiles/*` PNG responses server-side via `TileServerCache` (`tile_server/cache.py`: 45-min `MapIdCache` with single-flight locking + reference-counted `_inflight_waiters` cleanup + 60-min `TileByteCache` + pooled `requests.Session` with redirect block and `?token=` log redaction in `webmap/backend/main.py`) rather than redirecting browsers with raw GEE tokens, paired with a **COG exporter** (`scripts/export_tiles.py` for Cloud Storage + CDN pre-rendered tiles).

## D9. P1 — Python Version, Packaging, Linting & License
- **Status**: Selected Default (Pending Team Sign-off)
- **Python Version**: **`3.14`** for local `.venv` (currently `Python 3.14.3` locally; `notebooks/00_gee_check_output.ipynb` metadata records `3.14.10`; minimum syntax compatibility `>=3.10` in `pyproject.toml:10`, `requirements.txt:1`).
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
- **Administrative Boundaries**: `FAO/GAUL/2025/level1` (states, `GAUL0_NAME == 'India'`, `GAUL1_NAME`) and `FAO/GAUL/2025/level2` (districts, `GAUL2_NAME`) as implemented in `webmap/backend/main.py` (superseding the 2015 GAUL IDs recorded in D1). Note: India national boundary source for disputed regions remains pending team sign-off.
- **CRS & Area Standard**: `EPSG:4326` for GeoJSON exchange/export; areas computed in hectares (`ha`) using `ee.Image.pixelArea().divide(10000)` or geodesic `geometry.area() / 10000` (`scripts/metrics_hansen.py:259, 276`).

## D11. Phase 15 Feasibility Gate — Existing Roads/Rails
- **Status**: **DEFER TO FUTURE WORK** (per `TASKS.md` E1–E3 gate rule: *"If any check fails, skip rest of phase and list under Future Work"*; skip E4–E8 for now).
- **E1 (OSM Data Acquisition — FAIL)**:
  - **Environment check (`.venv`, Python `3.14.3`)**: `requests` (`2.34.2`), `numpy` (`2.5.5`), `networkx` (`3.7`), and `earthengine-api` (`1.7.55`) are installed; `osmnx`, `shapely`, `rasterio`, and `geopandas` are **not installed**, and no local Geofabrik extract (`south-india-latest.osm.pbf`) is present.
  - **Overpass API check (South India corridor bbox `[77.00, 8.80, 77.30, 9.05]` in `EPSG:4326`, `notebooks/osm_feasibility_check.py`)**:
    - Sandboxed execution failed with `HTTP 403` policy blocks on `overpass-api.de` and `overpass.kumi.systems`.
    - Unsandboxed live network probes also failed across all three tested public Overpass endpoints:
      - `https://overpass-api.de/api/interpreter`: `HTTP 406 Not Acceptable` (default User-Agent), `HTTP 502 Gateway Timeout` (*"All query workers are busy and the request queue is full"*, custom User-Agent), and `ReadTimeoutError` (20 s) on a minimal count query.
      - `https://overpass.kumi.systems/api/interpreter`: `HTTP 429` without custom User-Agent; `HTTP 200` HTML error page (`JSONDecodeError`) with custom User-Agent.
      - `https://overpass.private.coffee/api/interpreter`: `HTTP 200` HTML OSM3S runtime error (`open64: 2 No such file or directory /opt/osm/db//osm3s_osm_base`).
  - **Blocker**: Live public Overpass API endpoints are too unreliable/rate-limited for interactive user routing requests, and no offline Geofabrik vector store exists in the repo.
- **E2 (Cost Grid Rasterization — PASS on synthetic fallback)**:
  - Pure-`numpy` supercover line rasterization (`notebooks/osm_feasibility_check.py:rasterize_lines_numpy`) onto `100 m` `EPSG:4326` grids runs in `0.0001–0.0002 s` (`200x200`) and `0.0005–0.0009 s` (`450x450`) with zero heavy GIS dependencies.
  - Applying a `0.2–0.5x` cost discount (`0.3x` tested) integrates into `CostGrid` (`scripts/route_local.py`), with one minor note: `_cell_traversal_cost` (`scripts/route_local.py:458`, called by `get_neighbors` at `scripts/route_local.py:569`) currently floors `weighted_cost` at `1.0` (`1.0 + max(0.0, raw_cost - 1.0) * config.forest_weight` and `return max(1.0, weighted_cost)`), so forest cells get the full discount while sub-`1.0` open-land discounts would require a small update to `_cell_traversal_cost` (`heuristic` already uses `min(1.0, grid.min_cost)`).
- **E3 (Routing Runtime Benchmark — PASS on synthetic `200x200` grid)**:
  - 8-connected routing via `scripts/route_local.py:dijkstra_shortest_path` on a synthetic `200x200` (`20 km x 20 km` @ `100 m`) `CostGrid` with a `0.3x` corridor discount mask completed well under the `<10 s` target:
    - **Dijkstra** (`use_astar=False`): `0.0579–2.1929 s` across runs (`312` cells, total cost `985.37`).
    - **A\*** (`use_astar=True`): `0.0584–2.2250 s` across runs (`312` cells, total cost `985.37`).
- **Recommendation & Re-entry Criteria**:
  - **Defer E4–E8 to Future Work** because E1 failed under both sandboxed and live Overpass tests.
  - Revisit Phase 15 only if the team provisions a reliable local/pre-indexed road & rail source (e.g., a pre-filtered Geofabrik India GeoJSON/SQLite/PostGIS extract or self-hosted Overpass cache) rather than relying on public Overpass endpoints at request time.

## D12. Phase 8 Change Detection, Compliance & Ecological Risk Defaults (M1, M3, M4, M5)
- **Status**: Decided (Approved defaults matching implemented C1–C3 pipeline)
- **M1 / M3 (Area Source & Clearing/Road Screening)**:
  - `detect_forest_change` (`scripts/change_detection.py`, exposed via `POST /api/change`) runs on the **selected state/district** (resolved server-side via `region_type` + `region_name` + `state_name` from `data/forestwatch.db` so large states never hit the `500 KB` payload cap) or the **selected route corridor** (`buildRouteAoiGeometry`).
  - Combines Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`) NDVI drop (`> 0.3` and later NDVI `< 0.3`) with Hansen GFC `lossyear` (`2015–2024`, `2019–2024` default) and screens linear road-like patches via Polsby-Popper circularity (`< 0.28`) and elongation (`> 6.5`), reporting patch areas in `ha`.
- **M4 (Boundary Source & Compliance Screening)**:
  - `check_boundary_compliance` (`scripts/compliance.py`, exposed via `POST /api/compliance`) uses an operator-supplied official `approved_boundary` GeoJSON (including multi-feature `FeatureCollection` uploads validated up to `500 KB`) when available, and otherwise falls back to a symmetric geodesic `buffer_fallback` (`1000 m` default; `500 m` / `1000 m` / `2000 m` selectable).
  - Every payload records `boundary_source` (`"approved_boundary"` vs `"buffer_fallback"`), `bufferWidthM`, `crs` (`EPSG:4326`), `resolutionM` (`30`), and a mandatory disclaimer framing flags strictly as geospatial evidence for review rather than legal findings (see `docs/boundary_source.md`).
- **M5 (Impact Indicators & Ecological Risk Score)**:
  - `assess_ecological_impact` (`scripts/impact.py`, exposed via `POST /api/impact`) evaluates the buffered route corridor (`route_coords` + `corridor_width_m`, with `aoi_geometry: null` from the route UI) to report `forestAreaLostHa`, `patchesCreated`, `meanPatchSizeDeltaHa` (via `connectedComponents`), `protectedAreasCrossed` (`WCMC/WDPA/current/polygons`), `ecoregionsCrossed` (`RESOLVE/ECOREGIONS/2017`), and a composite `0–100` `ecologicalRiskScore` (`_compute_ecological_risk_score`: Forest Loss `0–35` + Fragmentation `0–25` + Protected Areas `0–30` + Ecoregion Diversity `0–10`).
- **Note on M2 (Accuracy Assessment)**: `evaluate_accuracy_metrics` (`scripts/accuracy_assessment.py`, `POST /api/accuracy`) is implemented and hardened, but remains pending real GPS/visual-interpretation reference samples in `docs/accuracy.md`.

## D13. Phase 3 S4 — Named Regions Search (Deferred)
- **Status**: Decided (**DEFER TO FUTURE WORK**)
- **Decision**: Defer/drop vernacular named-region search (`Western Ghats`, `northern plains`, etc.) from the active prototype scope.
- **Rationale**: `RESOLVE/ECOREGIONS/2017` models biodiversity ecoregions rather than everyday physiographic names, and no verified named-region polygon dataset is approved for India. Listed in `docs/future_work.md`.

