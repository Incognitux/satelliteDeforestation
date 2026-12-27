# ForestWatch — India Forest Cover & Eco-Friendly Routing

An interactive web application for monitoring forest cover in India and generating eco-friendly infrastructure routes using Hansen Global Forest Change and Sentinel-2 imagery via Google Earth Engine (GEE).

> **Canonical task tracker:** See [`TASKS.md`](TASKS.md) for current task status, blockers, and technical debt.

## Features

- **India Forest Cover Map** — Hansen GFC v1.13 (`30%` canopy threshold, 30 m resolution, `2000–2024`) served via a server-side PNG tile proxy (`tile_server/cache.py`, no raw GEE tokens exposed)
- **State & District Metrics** — FAO GAUL 2025 Level 1 & Level 2 boundaries, search, forest area (hectares), cover %, annual loss, and 10-year trend (`2015–2024` default)
- **Composite Cost Surface (M3) & Eco-Friendly Route Comparison (C4, Phases 10–14)** — Multi-factor cost surface combining Hansen canopy cover, historical loss, WDPA protected areas, JRC surface water, and SRTM terrain slope; single-fetch 5-band corridor grid (`cost`, `slope`, `forest_cost`, `protected_cost`, `water_cost`) supports `road`, `rail` (`railway`), `pipeline`, and `transmission` constraints, local 3-preset comparison (`Fastest (Terrain Only)`, `Balanced (Recommended)`, `Greenest (Forest Avoidance)`), Pareto trade-off sweep + automatic knee selection, forest-crossing segment overlays, and GEE detour fallback (`generate_alternative_routes_gee`) on local grid failure or when `use_local_routing=False`
- **Two-Year Change Detection (C1)** — Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`, 10 m) + Hansen GFC clearing and linear road-like patch detection
- **Boundary Compliance Screening (C2)** — Compares detected clearings against an official `approved_boundary` GeoJSON or a symmetric `buffer_fallback` (`500 m`, `1000 m` default, or `2000 m`), explicitly recording `boundary_source` and framing flags strictly as evidence for field/regulatory review
- **Ecological Impact & Fragmentation (C3)** — Computes forest area lost (ha), `connectedComponents` fragmentation indicators, WDPA protected areas & RESOLVE ecoregions crossed, and a composite ecological risk score (`0–100`)
- **Persistent Caching & Storage (D1, T1)** — Thread-safe TTL tile/map-ID cache, pre-compressed GeoJSON responses, SQLite WAL cache (`data/forestwatch.db`), PostgreSQL/PostGIS schema & dry-run migrator (`scripts/db_migrate.py`), and GCS COG exporter (`scripts/export_tiles.py`)
- **Accuracy Assessment Scaffold (M2)** — Confusion matrix, producer's/user's accuracy, and Cohen's kappa (`scripts/accuracy_assessment.py`, `POST /api/accuracy`) for real ground-truth reference samples (target `>= 80%`)

## Architecture

```
├── scripts/                    # Reusable GEE/Python processing modules
│   ├── metrics_hansen.py       # Primary forest metrics & routing cost grid (Hansen GFC v1.13)
│   ├── metrics.py              # Legacy Dynamic World metrics helper
│   ├── cost_surface.py         # Composite ecological cost surface (forest, loss, WDPA, water, slope)
│   ├── route.py                # GEE direct, detour, and alternative routing
│   ├── route_local.py          # Local Dijkstra/A* & alternative routes (bounded adaptive grids)
│   ├── change_detection.py     # Sentinel-2 + Hansen clearing & linear feature detection (C1)
│   ├── compliance.py           # Approved boundary vs. buffer fallback screening (C2)
│   ├── impact.py               # Fragmentation, WDPA/ecoregion crossings & risk score (C3)
│   ├── accuracy_assessment.py  # Confusion matrix & GEE point sampling scaffold (M2)
│   ├── database.py             # SQLite WAL persistence + in-memory boundary caches (D1)
│   ├── db_migrate.py           # SQLite -> PostgreSQL + PostGIS migration CLI (D1)
│   ├── export_tiles.py         # GEE -> GCS Cloud Optimized GeoTIFF export CLI (T1)
│   ├── precompute_demo.py      # Demo precomputation (16 forested states + up to 5 districts each)
│   └── precompute_metrics.py   # Full precomputation (all states & districts)
├── tile_server/
│   └── cache.py                # Thread-safe MapIdCache (45m TTL) + TileByteCache (60m TTL) (T1)
├── webmap/
│   ├── backend/
│   │   └── main.py             # FastAPI server, API routes, bounded job store, PNG tile proxy
│   └── frontend/               # Vanilla HTML/CSS/JS + Leaflet (loaded via CDN in index.html)
│       ├── index.html
│       ├── style.css
│       └── app.js
├── database/
│   └── schema.sql              # PostgreSQL 15+ / PostGIS 3+ schema (D1)
├── tests/                      # Offline unit & API wiring tests (mocked GEE)
├── data/
│   └── forestwatch.db          # Pre-populated SQLite WAL cache (WAL sidecars git-ignored)
├── notebooks/                  # Exploration notebooks (outputs kept cleared)
├── docs/                       # Decisions, setup, boundary rules, local steps, CLI reference
├── init.py                     # Interactive Earth Engine OAuth helper (requires EE_PROJECT)
└── TASKS.md                    # Canonical project task tracker
```

## Quick Start

### Prerequisites

- Python `3.10+` (tested on Python `3.14.3`)
- Google Cloud Project with the Earth Engine API enabled
- Earth Engine user OAuth credentials or a Google Cloud service account key

### 1. Clone & Create Virtual Environment

```bash
git clone https://github.com/Incognitux/satelliteDeforestation.git
cd satelliteDeforestation
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **Linux / macOS (bash/zsh):**
  ```bash
  source .venv/bin/activate
  ```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

*(For optional editable package / dev tools, see [`docs/setup.md`](docs/setup.md) and `pyproject.toml`.)*

### 3. Configure & Authenticate Earth Engine

`EE_PROJECT` is **required** (there is no hardcoded fallback project ID):

- **Option A — Interactive OAuth (local development):**
  - Windows PowerShell:
    ```powershell
    $env:EE_PROJECT="<your-gcp-project-id>"
    python init.py
    ```
  - Linux / macOS:
    ```bash
    export EE_PROJECT="<your-gcp-project-id>"
    python init.py
    ```

- **Option B — Service Account (server / deployment):**
  - Windows PowerShell:
    ```powershell
    $env:GOOGLE_APPLICATION_CREDENTIALS="C:\path\to\service-account.json"
    $env:EE_PROJECT="<your-gcp-project-id>"
    ```
  - Linux / macOS:
    ```bash
    export GOOGLE_APPLICATION_CREDENTIALS="/path/to/service-account.json"
    export EE_PROJECT="<your-gcp-project-id>"
    ```

### 4. Run Backend & Open Web App

```bash
python -m webmap.backend.main
```

Navigate to **http://localhost:8000**.

*(For auto-reload during development: `python -m uvicorn webmap.backend.main:app --host 127.0.0.1 --port 8000 --reload`.)*

### 5. Run Offline Tests & Quality Checks

```bash
# Offline unit, calibration, harness & ASGI security/performance tests (mocked GEE)
python -m unittest discover -s tests -v

# Live GEE calibration & headless screenshot runner (requires EE_PROJECT; use --mode offline-check without GEE)
python scripts/verify_live_gee_and_screenshots.py --mode offline-check

# Local lint, type-check, bytecode, and frontend syntax checks
ruff check .
mypy scripts/database.py scripts/db_migrate.py scripts/export_tiles.py scripts/verify_live_gee_and_screenshots.py scripts/route.py scripts/route_local.py tile_server --ignore-missing-imports
python -m compileall -q scripts tile_server webmap/backend init.py tests
node --check webmap/frontend/app.js
```

## Security & Performance Architecture

- **API Hardening (`webmap/backend/main.py`):** `MaxRequestBodySizeMiddleware` (`1 MiB` HTTP `413` cap), explicit CORS origin allowlist (`FORESTWATCH_CORS_ORIGINS`, `allow_credentials=False`), `Content-Security-Policy`, `Permissions-Policy`, `Cache-Control: no-store` on dynamic `/api/*` responses, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, sanitized HTTP `400`/`500`/`job` errors, India bounds (`[68.0, 6.0, 98.0, 38.0]`) & GeoJSON depth/size limits, metrics queue backpressure (`MAX_PENDING_METRICS_JOBS=32`), and default loopback bind (`FORESTWATCH_HOST=127.0.0.1`).
- **Zero Client-Side GEE Token Exposure:** Tile endpoints enforce India overlap + zoom `0..18`, block upstream redirects, redact `?token=` from server logs, and proxy PNG bytes via `TileServerCache` (`tile_server/cache.py`: 45-min `MapIdCache` + reference-counted `_inflight_waiters` cleanup + 60-min `TileByteCache` + pooled `requests.Session`).
- **XSS-Safe Frontend (`webmap/frontend/app.js`):** All API/GeoJSON-derived text is escaped or built via DOM `textContent` nodes, uploaded GeoJSON files are checked (`<= 500 KB`, `.json`/`.geojson`) before reading, with `AbortController` request cancellation and mutually exclusive right drawers.
- **Low-Latency Caching:** Pre-serialized & gzip-compressed GeoJSON byte buffers for `/api/states` (`8.28 ms` warm median) and `/api/districts` (`4.28 ms` warm median) backed by SQLite WAL mode (`scripts/database.py`) and `asyncio.to_thread` non-blocking handlers.

## Configuration

| Environment Variable | Default | Description |
|---------------------|---------|-------------|
| `EE_PROJECT` | *(Required)* | Google Cloud project ID for Earth Engine (no hardcoded fallback) |
| `GOOGLE_APPLICATION_CREDENTIALS` | — | Path to GCP service account JSON key |
| `FORESTWATCH_DB_PATH` | `data/forestwatch.db` | Override SQLite cache database path |
| `FORESTWATCH_CORS_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | Comma-separated allowed CORS origins |
| `FORESTWATCH_HOST` | `127.0.0.1` | Bind host for `python -m webmap.backend.main` |
| `FORESTWATCH_PORT` | `8000` | Bind port for `python -m webmap.backend.main` |
| `DATABASE_URL` | — | PostgreSQL + PostGIS connection string for `scripts/db_migrate.py` |
| `GCS_BUCKET` | — | Target GCS bucket for `scripts/export_tiles.py` COG exports |

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | `GET` | Health check and Earth Engine initialization status |
| `/api/cache/stats` | `GET` | SQLite metrics cache and in-memory `TileServerCache` statistics |
| `/api/states` | `GET` | Indian state boundaries (FAO GAUL 2025 Level 1, pre-compressed gzip support) |
| `/api/districts?state=X` | `GET` | District boundaries for a state (FAO GAUL 2025 Level 2) |
| `/api/metrics` | `POST` / `GET` | Forest metrics for region/geometry (`POST` defaults to `use_hansen=False` to serve the 76 cached `dynamic_world` rows instantaneously, pass `use_hansen=True` for Hansen GFC; `GET` defaults to `use_hansen=True`) |
| `/api/metrics/status/{job_id}` | `GET` | Poll bounded async metrics job (`MAX_JOBS=500`, `3600s` TTL) |
| `/api/route` | `POST` | Single eco-friendly route, direct comparison, and alternatives (`road` / `rail` / `pipeline` / `transmission`, optional `preset`) |
| `/api/route/compare` | `POST` | 3-preset route comparison (`fastest`, `balanced`, `greenest`), forest-crossing segments, impact breakdown, and Pareto knee sweep |
| `/api/route/tradeoff` | `POST` | Forest-weight Pareto trade-off sweep (`0..20`) and automatic knee weight (`find_knee_weight`) |
| `/api/change` | `POST` | Two-year Sentinel-2 + Hansen clearing and linear road-like patch detection (C1; accepts geometry or `region_type`/`region_name` lookup) |
| `/api/compliance` | `POST` | Clearing comparison against `approved_boundary` or `buffer_fallback` (C2) |
| `/api/impact` | `POST` | Forest loss, fragmentation indicators, WDPA/ecoregion crossings & risk score (C3) |
| `/api/accuracy` | `POST` | Confusion matrix & accuracy assessment on user-supplied reference samples (M2) |
| `/tiles/*` | `GET` | Server-side PNG tile proxy (`/tiles/forest-cover/{z}/{x}/{y}.png`, `/tiles/forest-loss/{z}/{x}/{y}.png`, `/tiles/cost-surface/{z}/{x}/{y}.png`) |

### Example: Compare Route Presets

```bash
curl -X POST http://localhost:8000/api/route/compare \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.0,13.2],"infrastructure_type":"road"}'
```

## Data Sources

| Layer | Dataset ID | Resolution | Coverage / Notes |
|-------|------------|------------|------------------|
| Forest Cover & Loss | `UMD/hansen/global_forest_change_2025_v1_13` | 30 m | `2000–2024`; `treecover2000 >= 30%`, `datamask == 1`, MMU `0.5 ha` |
| Optical Imagery (C1) | `COPERNICUS/S2_SR_HARMONIZED` | 10 m | `2015–present`; `CLOUDY_PIXEL_PERCENTAGE < 20`, QA60 + SCL cloud mask, annual median |
| Terrain Slope | `USGS/SRTMGL1_003` | 30 m | Derived via `ee.Terrain.slope()` |
| Protected Areas | `WCMC/WDPA/current/polygons` | Vector | Filtered to `PARENT_ISO == 'IND'` |
| Surface Water | `JRC/GSW1_4/GlobalSurfaceWater` | 30 m | River and water crossing cost barrier |
| Ecoregions | `RESOLVE/ECOREGIONS/2017` | Vector | Wildlife/ecoregion crossing indicators |
| State & District Boundaries | `FAO/GAUL/2025/level1`, `FAO/GAUL/2025/level2` | Vector | `GAUL0_NAME == 'India'` (see `docs/boundary_source.md`) |

## Pre-computing Metrics (Optional)

```bash
# Demo (16 major states + up to 5 districts each)
python scripts/precompute_demo.py

# Full (all Indian states + districts)
python scripts/precompute_metrics.py
```

Both scripts require `EE_PROJECT` and accept `--dataset hansen|dw` (default: `hansen`).

## Documentation

- [`TASKS.md`](TASKS.md) — Canonical task tracker
- [`handoff.md`](handoff.md) — Team handoff & architecture notes
- [`docs/setup.md`](docs/setup.md) — Detailed setup & troubleshooting guide
- [`docs/manual-commands.md`](docs/manual-commands.md) — CLI, API, and database command reference
- [`docs/decisions.md`](docs/decisions.md) — Architecture & methodology decisions (`D1–D13`)
- [`docs/calibration.md`](docs/calibration.md) — Baseline & eco-weight preset calibration (`B2`, `W2`)
- [`docs/boundary_source.md`](docs/boundary_source.md) — Boundary source & compliance rules (`M4`)
- [`docs/local-steps.md`](docs/local-steps.md) — Local processing justification log (`P4`)
- [`docs/accuracy.md`](docs/accuracy.md) — Accuracy assessment methodology (`M2`)
- [`docs/future_work.md`](docs/future_work.md) — Known limitations & research roadmap (`R4`)
- [`docs/references.md`](docs/references.md) — Academic citations, GEE datasets & policy framework (`R5`)

## License

MIT License (see `docs/decisions.md` D9).

---

**Built for**: BMSIT&M Environmental Science Project BCSP508 (Batch 39, 2026-27)  
**SDG Targets**: 15.1, 15.2, 15.5, 15.9
