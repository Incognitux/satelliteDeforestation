# ForestWatch — Team Handoff Document

**Project:** BMSIT&M Environmental Science Project BCSP508, Batch 39 (2026-27)  
**Repo:** `satelliteDeforestation`  
**Canonical Task Tracker:** [`TASKS.md`](TASKS.md)  
**Last updated:** 2026-12-07

---

## Project Summary

ForestWatch is an interactive web map for monitoring forest cover in India and generating eco-friendly infrastructure routes (`road`, `rail`/`railway`, `pipeline`, `transmission`). It uses **Google Earth Engine (GEE)** with **Hansen Global Forest Change (`UMD/hansen/global_forest_change_2025_v1_13`)** as the primary forest dataset (`30%` canopy threshold) and **Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`)** for two-year clearing and linear-road change detection.

**Core features (implemented):**
1. India forest cover & annual loss tile map (`2000–2024`) served via a server-side PNG tile proxy (`tile_server/cache.py`, no raw GEE `?token=` URLs leaked to the client)
2. State/district boundaries (`FAO/GAUL/2025/level1` & `level2`) with pre-compressed GeoJSON caching, SQLite WAL storage, and search
3. **Eco-friendly route comparison tool (C4 + M3 + Phases 10–14)** — single-fetch 5-band cost surface (canopy cover, historical loss, WDPA protected areas, JRC surface water, SRTM slope), local Dijkstra/A* with infrastructure constraints (`road`, `rail`, `pipeline`, `transmission`), 3-preset route comparison (`Fastest (Terrain Only)`, `Balanced (Recommended)`, `Greenest (Forest Avoidance)`), Pareto trade-off curve + automatic knee selection (`compute_tradeoff_sweep`, `find_knee_weight`), forest-crossing segment overlays, `How it works` info panel, and GEE detour fallback
4. **Change detection (C1)** — two-year Sentinel-2 NDVI + Hansen GFC clearing and linear road-like patch detection (`POST /api/change`)
5. **Boundary compliance screening (C2)** — compares clearings against an optional official `approved_boundary` or symmetric `buffer_fallback` (`500 m` / `1000 m` default / `2000 m`, `POST /api/compliance`)
6. **Ecological impact & fragmentation (C3)** — forest loss (ha), `connectedComponents` fragmentation indicators, WDPA/RESOLVE crossings, and ecological risk score (`POST /api/impact`)
7. **Accuracy assessment scaffold (M2)** — confusion matrix, kappa, and GEE point sampling (`POST /api/accuracy`; requires real ground-truth samples)

**Scope:** India only (`[68.0, 6.0, 98.0, 38.0]`). No other countries.

---

## Architecture

```
webmap/
├── backend/                  # FastAPI server
│   └── main.py               # API endpoints, lazy GEE init, bounded job store, PNG tile proxy
├── frontend/                 # Vanilla HTML/CSS/JS + Leaflet (CDN in index.html)
│   ├── index.html            # Map + header + 3 panes (left metrics/C1, route/C2-C4, layers)
│   ├── style.css             # Design system
│   └── app.js                # Map logic, UI state, AbortController fetches, C1-C4 controls
tile_server/
└── cache.py                  # Thread-safe MapIdCache (45m TTL) + TileByteCache (60m TTL)
scripts/                      # Reusable GEE/Python processing
├── metrics_hansen.py         # Forest metrics & multi-factor routing cost grid (Hansen GFC)
├── metrics.py                # Legacy Dynamic World metrics helper
├── cost_surface.py           # Composite ecological cost surface (forest, loss, WDPA, water, slope)
├── route.py                  # GEE direct, detour, and alternative routing
├── route_local.py            # Local Dijkstra/A* & distinct alternative routes
├── change_detection.py       # C1: Sentinel-2 + Hansen clearing & linear road detection
├── compliance.py             # C2: Approved boundary vs. buffer fallback screening
├── impact.py                 # C3: Fragmentation, WDPA/ecoregion crossings & risk score
├── accuracy_assessment.py    # M2: Confusion matrix & GEE sampleRegions scaffold
├── database.py               # SQLite WAL cache + in-memory boundary caches
├── db_migrate.py             # D1: SQLite -> PostgreSQL + PostGIS migrator
└── export_tiles.py           # T1: GEE -> GCS Cloud Optimized GeoTIFF exporter
database/
└── schema.sql                # PostgreSQL + PostGIS schema
tests/                        # Offline unit & API wiring tests (mocked GEE)
notebooks/                    # Exploration notebooks (keep outputs cleared)
data/                         # Small inputs + pre-populated SQLite cache (forestwatch.db)
docs/                         # Decisions, setup, boundary rules, local steps, CLI reference
```

---

## Quick Start

### Prerequisites
- Python `3.10+` (tested on Python `3.14`)
- Google Cloud Project with Earth Engine API enabled (`EE_PROJECT` env var — **no hardcoded default**)
- Earth Engine OAuth or service account credentials

### Setup
```bash
cd satelliteDeforestation
python -m venv .venv
```
- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  ```
- **Linux / macOS (bash):**
  ```bash
  source .venv/bin/activate
  pip install -r requirements.txt
  ```

### GEE Auth (one-time)
- **Windows (PowerShell):**
  ```powershell
  $env:EE_PROJECT="<your-gcp-project-id>"
  python init.py
  ```
- **Linux / macOS (bash):**
  ```bash
  export EE_PROJECT="<your-gcp-project-id>"
  python init.py
  # Or set GOOGLE_APPLICATION_CREDENTIALS=/path/to/service-account.json
  ```

### Run Backend
- **Windows (PowerShell):**
  ```powershell
  $env:EE_PROJECT="<your-gcp-project-id>"
  .\.venv\Scripts\python.exe -m webmap.backend.main
  ```
- **Linux / macOS (bash):**
  ```bash
  export EE_PROJECT="<your-gcp-project-id>"
  .venv/bin/python -m webmap.backend.main
  # Serves at http://localhost:8000
  ```

---

## Key Configuration

| Setting | Value | Location |
|---------|-------|----------|
| GEE Project (`EE_PROJECT`) | Required env var (no fallback) | `webmap/backend/main.py:148-174` |
| India Bounds | `[68.0, 6.0, 98.0, 38.0]` | `webmap/backend/main.py:99` |
| Tree Cover Threshold | `30%` (`DEFAULT_TREE_COVER_THRESHOLD = 30`) | `scripts/metrics_hansen.py:34`, `webmap/backend/main.py:103` |
| Min Mapping Unit | `0.5 ha` | `scripts/metrics_hansen.py:35` |
| Persistence Years | `2` | `scripts/metrics_hansen.py:36` |
| Forest Corridor Width | `2000 m` | `webmap/backend/main.py:105` |
| Local Routing Scale | `100 m` (auto-scales under 220k px) | `webmap/backend/main.py`, `scripts/metrics_hansen.py` |
| Infrastructure Constraints (`INFRASTRUCTURE_CONFIGS`) | `road` (`30°`, `60 m`), `rail`/`railway` (`2°`, `30 m`), `pipeline` (`25°`, `20 m`), `transmission` (`35°`, `40 m`) | `scripts/route_local.py:47-74` |
| Route Presets (`ROUTE_PRESETS`) | `fastest` (`forest_weight=0.0`), `balanced` (`2.5` default / Pareto knee), `greenest` (`10.0`) | `scripts/route_local.py:76-92` |
| Bounded Job Store | `MAX_JOBS = 500`, `JOB_TTL_SECONDS = 3600`, `MAX_PENDING_METRICS_JOBS = 32` | `webmap/backend/main.py:110-112` |
| Max Request / GeoJSON Payload | `1 MiB` (`1_048_576` B) HTTP body cap; `500 KB` GeoJSON limit; nesting depth `<= 8` | `webmap/backend/main.py` |
| Bind Host / Port (`FORESTWATCH_HOST` / `FORESTWATCH_PORT`) | Defaults to `127.0.0.1:8000` (loopback) | `webmap/backend/main.py:2552-2553` |

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Health check & `ee_initialized` flag |
| `GET` | `/api/cache/stats` | SQLite metrics cache + `TileServerCache` statistics |
| `GET` | `/api/states` | State boundaries (GeoJSON, pre-compressed gzip support) |
| `GET` | `/api/districts?state=X` | District boundaries for state (GeoJSON, gzip support) |
| `POST` | `/api/metrics` | Cached metrics lookup or async job (`use_hansen=False` by default to serve the 76 cached `dynamic_world` rows instantaneously; pass `use_hansen=True` for Hansen GFC) |
| `GET` | `/api/metrics` | Synchronous metrics query for small geometries (defaults to `use_hansen=True`) |
| `GET` | `/api/metrics/status/{job_id}` | Poll async metrics job status |
| `POST` | `/api/route` | Single eco-friendly route, direct comparison, and alternative routes (`preset` / `road` / `rail` / `pipeline` / `transmission`) |
| `POST` | `/api/route/compare` | Compare `Fastest (Terrain Only)`, `Balanced (Recommended)`, and `Greenest (Forest Avoidance)` presets in one GEE grid fetch, with forest-crossing segments, impact components, and Pareto sweep |
| `POST` | `/api/route/tradeoff` | Run `forest_weight` Pareto trade-off sweep (`0..20`) and compute automatic knee weight (`find_knee_weight`) |
| `POST` | `/api/change` | Two-year Sentinel-2 + Hansen clearing & linear road detection (C1; supports geometry or server-side `region_type`/`region_name`) |
| `POST` | `/api/compliance` | Approved boundary vs. buffer fallback clearing screening (C2) |
| `POST` | `/api/impact` | Forest loss, fragmentation, WDPA/ecoregion crossings & risk score (C3) |
| `POST` | `/api/accuracy` | Confusion matrix & accuracy metrics on real reference samples (M2) |
| `GET` | `/tiles/forest-cover/{z}/{x}/{y}.png` | Proxied forest cover PNG tiles (Hansen GFC) |
| `GET` | `/tiles/forest-loss/{z}/{x}/{y}.png` | Proxied annual forest loss PNG tiles (Hansen GFC) |
| `GET` | `/tiles/cost-surface/{z}/{x}/{y}.png` | Proxied composite cost surface PNG tiles |

---

## Frontend Structure (`webmap/frontend/`)

### Panes & C1–C4 UI Controls (`index.html`, `app.js`)
- **Left (`#left-pane`)**: State/district search, forest metrics, 10-year trend chart, and **C1 Change Detection** (`#change-detection-panel`: `#change-year-before`, `#change-year-after`, `#detect-clearings-btn`, `#change-results`)
- **Right (`#route-tool`)**:
  - **Route Comparison (`#route-form`, Phases 10–14 & R1–R2)**: Start/destination point pickers, `#infrastructure-type` (`road` / `rail` / `pipeline` / `transmission`), `#preset-segmented-control` (`Fastest`, `Balanced • Recommended`, `Greenest`), `#generate-route` (`Generate Routes`), `#route-results` (savings banner, 3-column comparison table with `Shortest` / `Least Forest` / impact component breakdown, Canvas distance-vs-forest Pareto trade-off chart with preset markers), and `#how-it-works-panel` (cost surface, presets, trade-off curve, limitations)
  - **C2 & C3 Impact & Compliance Review** (`#route-assessment-panel`): `#buffer-width-select` (`500 m`, `1000 m` default, `2000 m`), `#approved-boundary-input` / `#approved-boundary-file` GeoJSON upload, `#assess-impact-compliance-btn`, `#detect-corridor-clearings-btn`, `#impact-results`, `#compliance-results`, `#route-change-results`
- **Right (`#layer-tool`)**: Toggleable base layer, `#layer-forest`, `#layer-loss`, `#layer-clearings` (C1), `#layer-states`, `#layer-districts`, `#layer-fastest-route` (`#ff7f00` dashed), `#layer-balanced-route` (`#377eb8` solid), `#layer-greenest-route` (`#4daf4a` dotted), `#layer-forest-segments` (`#d62728` dashed)

### Key JS State (`app.js:169-224`)
```js
state = {
  map: L.Map,
  layers: { base, forestCover, forestLoss, clearings, states, districts, routes: { fastest, balanced, greenest }, forestSegments, startMarker, endMarker },
  ui: { leftPaneOpen, routeToolOpen, routeMode, placingPoint, selectedPreset, selectedState, selectedDistrict, layerToolOpen },
  data: { states, districts, currentTrendData, lastRouteData, lastEcoRouteCorridor, lastImpactData, lastComplianceData, lastChangeData, lastAssessmentPreset },
  controllers: { districts, metrics, trend, route, impact, compliance, change },
  metricsJob: null
}
```

**Basemap:** OSM Humanitarian (HOT) — `https://{s}.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png`

---

## Caching & Tile Proxy Architecture

- **Pre-compressed GeoJSON + In-Memory Boundary Cache:** `scripts/database.py` caches states/districts in memory behind `_cache_lock`, and `webmap/backend/main.py` maintains pre-serialized and gzip-compressed GeoJSON byte buffers (`_states_json_bytes`, `_states_gzip_bytes`, `_districts_payload_cache`) serving `Accept-Encoding: gzip` directly with `Cache-Control: public, max-age=3600`.
- **SQLite WAL Mode:** `scripts/database.py:45-52` enables `PRAGMA journal_mode=WAL;`, `PRAGMA synchronous=NORMAL;`, and `PRAGMA busy_timeout=5000;` on `data/forestwatch.db` (WAL/journal sidecars `*.db-wal`, `*.db-shm`, `*.db-journal` are git-ignored). Tables: `states`, `districts`, `forest_metrics` (with `method` and `tree_cover_threshold` columns and `idx_metrics_unique_norm`).
- **Server-Side PNG Tile Proxy (`tile_server/cache.py`):**
  - `MapIdCache` caches GEE `getMapId` metadata for **45 minutes** (`DEFAULT_MAP_ID_TTL_SECONDS = 2700`) with single-flight locking (`_inflight_waiters` reference-counted cleanup prevents lock leaks) so concurrent pan/zoom requests trigger only one `getMapId` call.
  - `TileByteCache` caches rendered PNG tile bytes (default **60 minutes** TTL, `2048` entries, `128 MB` max) and fetches upstream GEE tiles via a pooled `requests.Session` (`_http_session`, `allow_redirects=False`, India overlap + zoom `0..18` enforcement, and `?token=` log redaction).
  - Clients request `/tiles/*` from FastAPI and receive `image/png` bytes — raw GEE `?token=` strings never leave the server. On upstream `401`/`403`, `_fetch_tile_png_sync` invalidates the cached map ID and refreshes once automatically.

---

## Known Issues / Gotchas

| Issue | Status / Workaround |
|-------|---------------------|
| `sampleRectangle` `262,144`-pixel limit | `_compute_adaptive_corridor` in `scripts/metrics_hansen.py` auto-scales resolution (up to `500 m`) and shrinks corridor buffer to stay under `220,000` pixels; `main.py` runs `compute_route_local` when `use_local_routing=True` and falls back to `generate_alternative_routes_gee` on error or when `use_local_routing=False` (`compute_route_gee_hansen` exists in `scripts/route_local.py` as a standalone GEE helper) |
| No city polygon dataset in GEE | Districts only (`FAO/GAUL/2025/level2`) per `docs/decisions.md` D1 |
| In-memory job store (`jobs` dict) | Thread-safe & bounded (`MAX_JOBS=500`, `3600s` TTL), but does not survive process restarts; PostgreSQL `routing_jobs` schema + `scripts/db_migrate.py` ready for multi-worker production (D1) |
| M2 accuracy validation blocked on field data | Framework (`scripts/accuracy_assessment.py`, `POST /api/accuracy`) is implemented and tested, but requires real GPS ground-truth samples (never synthesize ground truth) |
| Legacy `scripts/metrics.py` | Retained for `POST /api/metrics` default (`use_hansen=False`, serving the 76 cached `dynamic_world` rows instantaneously) and `--dataset dw`; pass `use_hansen=True` on `POST /api/metrics` (or use `GET /api/metrics`, which defaults to `use_hansen=True`) for Hansen GFC (`scripts/metrics_hansen.py`) |

---

## Team Workflow (from `AGENTS.md`)

1. **Claim a task** in [`TASKS.md`](TASKS.md) (name + date)
2. **Work on one task per session** and touch only files listed for that task
3. **When done:** tick the box in `TASKS.md` and note cross-task impacts
4. **Ask before** adding local processing steps (document in [`docs/local-steps.md`](docs/local-steps.md))
5. **Never hardcode** coordinates, state names, sample regions, or GEE project IDs in pipeline code

---

## Key Files to Know

| File | Purpose |
|------|---------|
| [`AGENTS.md`](AGENTS.md) | Project rules, domain rules, conventions |
| [`TASKS.md`](TASKS.md) | Canonical task tracker |
| [`webmap/backend/main.py`](webmap/backend/main.py) | FastAPI backend, endpoints, validation, PNG tile proxy |
| [`webmap/frontend/app.js`](webmap/frontend/app.js) | Map UI, search, panes, C1–C4 controls |
| [`tile_server/cache.py`](tile_server/cache.py) | `MapIdCache`, `TileByteCache`, `TileServerCache` |
| [`scripts/metrics_hansen.py`](scripts/metrics_hansen.py) | Hansen GFC metrics & routing cost grid |
| [`scripts/cost_surface.py`](scripts/cost_surface.py) | Composite cost surface (forest, loss, WDPA, water, slope) |
| [`scripts/route_local.py`](scripts/route_local.py) | Local Dijkstra/A* & alternative routes |
| [`scripts/change_detection.py`](scripts/change_detection.py) | C1 Sentinel-2 + Hansen change detection |
| [`scripts/compliance.py`](scripts/compliance.py) | C2 Approved boundary vs. buffer fallback screening |
| [`scripts/impact.py`](scripts/impact.py) | C3 Fragmentation, crossings & risk score |
| [`scripts/accuracy_assessment.py`](scripts/accuracy_assessment.py) | M2 Confusion matrix & point sampling |
| [`scripts/database.py`](scripts/database.py) | SQLite WAL cache |
| [`scripts/db_migrate.py`](scripts/db_migrate.py) | SQLite -> PostgreSQL/PostGIS migration CLI |
| [`scripts/export_tiles.py`](scripts/export_tiles.py) | GEE -> GCS COG export CLI |

---

## Code Quality & Type-Safety Conventions (`ruff` + `mypy`)

- **Ruff (`pyproject.toml` `[tool.ruff.lint]`):** Enforces `select = ["E", "F", "W"]` (`ignore = ["E402", "E501"]`), including `F541` (no empty f-strings) and `W292` (trailing newline at EOF on every `.py` file).
- **Mypy (`pyproject.toml` `[tool.mypy]`):** Enforces `warn_return_any = true` and `disallow_untyped_defs = true` across `scripts/database.py`, `scripts/db_migrate.py`, `scripts/export_tiles.py`, `tile_server`, and their transitive imports (`metrics_hansen.py`, `cost_surface.py`, `metrics.py`):
  - Wrap `ee.Geometry.Rectangle(...)`, `ee.Image(...).clip(...)`, `.select(...)`, and `.filterDate(...)` return paths in `typing.cast(ee.Image / ee.Geometry, ...)` because `earthengine-api` `@_utils.accept_opt_prefix` decorators return `Any`.
  - Guard `.getInfo()` results against `None` (`or {}` / `float(... or 0.0)`) before indexing or dividing.
  - Pass integer literals (`maxPixels=1_000_000_000`) instead of `1e9` floats to `reduceRegion()`.
  - Annotate all inner helper functions (e.g., `_dims(...) -> Tuple[...]`).

---

## Testing Checklist

Before committing:
- [ ] Offline unit, calibration, harness & API test suite passes (mocked GEE; 1 live GEE smoke test skipped without `EE_PROJECT`): `python -m unittest discover -s tests -v`
- [ ] Live harness offline smoke check passes: `python scripts/verify_live_gee_and_screenshots.py --mode offline-check`
- [ ] CLI dry-run smoke checks pass:
  - `python scripts/export_tiles.py --dry-run --layers all --year 2024`
  - `python scripts/db_migrate.py --dry-run` (when `data/forestwatch.db` exists)
- [ ] Lint & type checks pass: `ruff check .` and `mypy scripts/database.py scripts/db_migrate.py scripts/export_tiles.py scripts/verify_live_gee_and_screenshots.py scripts/route.py scripts/route_local.py tile_server --ignore-missing-imports`
- [ ] Backend starts with `EE_PROJECT` set: `python -m webmap.backend.main`
- [ ] Health check passes: `curl http://localhost:8000/health`
- [ ] Route, C1 (`/api/change`), C2 (`/api/compliance`), and C3 (`/api/impact`) work in UI at `http://localhost:8000` with no console errors
- [ ] Notebook outputs cleared before committing
- [ ] No secrets committed (`.env`, service account JSON keys, hardcoded GEE project IDs)
