# ForestWatch — Manual Commands Reference

Quick reference for development, API testing, CLI utilities, and offline verification.

> Replace `<your-ee-project-id>` with your Google Cloud Earth Engine project ID. Use `.\.venv\Scripts\python.exe` on Windows PowerShell or `.venv/bin/python` on Linux/macOS (or activate `.venv` first and run `python`).

---

## Backend Server

### Start Backend

- **Windows (PowerShell):**
  ```powershell
  $env:EE_PROJECT="<your-ee-project-id>"
  .\.venv\Scripts\python.exe -m webmap.backend.main
  ```
- **Linux / macOS (bash):**
  ```bash
  export EE_PROJECT="<your-ee-project-id>"
  .venv/bin/python -m webmap.backend.main
  ```

### Start Backend with Auto-Reload (Development)

```bash
python -m uvicorn webmap.backend.main:app --host 127.0.0.1 --port 8000 --reload
```

---

## Offline Tests & Smoke Checks

### Run Full Offline Unit & API Test Suite

```bash
python -m unittest discover -s tests -v
```

### Lint, Type-Check & Syntax Checks

```bash
ruff check .
mypy scripts/database.py scripts/db_migrate.py scripts/export_tiles.py scripts/verify_live_gee_and_screenshots.py scripts/route.py scripts/route_local.py tile_server --ignore-missing-imports
python -m compileall -q scripts tile_server webmap/backend init.py tests
node --check webmap/frontend/app.js
```

### Live Calibration & Screenshot Verification (`scripts/verify_live_gee_and_screenshots.py`)

```bash
# Offline smoke check (no EE_PROJECT required)
python scripts/verify_live_gee_and_screenshots.py --mode offline-check

# Live GEE calibration & screenshot capture (requires EE_PROJECT)
python scripts/verify_live_gee_and_screenshots.py --mode live
```

### Dry-Run Database Migration Check (`scripts/db_migrate.py`)

```bash
python scripts/db_migrate.py --dry-run
```

*(Inspects `data/forestwatch.db` and validates `database/schema.sql` without connecting to PostgreSQL. For a live migration, set `DATABASE_URL` and omit `--dry-run`.)*

### Dry-Run COG Tile Export Plan (`scripts/export_tiles.py`)

```bash
python scripts/export_tiles.py --dry-run --layers all --year 2024
```

*(Validates export specs for `forest-cover`, `forest-loss`, and `cost-surface` without calling GEE. For a live GCS export, set `GCS_BUCKET` and `EE_PROJECT` and omit `--dry-run`.)*

---

## API Testing

### Health Check & Cache Stats

```bash
curl http://localhost:8000/health
curl http://localhost:8000/api/cache/stats
```

### States & Districts (GAUL 2025 Level 1 & Level 2)

```bash
curl http://localhost:8000/api/states
curl "http://localhost:8000/api/districts?state=Maharashtra"
```

### Forest Metrics (Cached / Async POST + Sync GET)

`POST /api/metrics` defaults to `use_hansen=False` to serve the `76` cached `dynamic_world` rows instantaneously (pass `"use_hansen": true` to query/compute Hansen GFC). `GET /api/metrics` defaults to `use_hansen=True`.

```bash
# Named region (checks SQLite cache first, else starts async job)
curl -X POST http://localhost:8000/api/metrics \
  -H "Content-Type: application/json" \
  -d '{"year_start":2015,"year_end":2024,"region_type":"state","region_name":"Karnataka"}'

# Custom geometry (async job; pass use_hansen: true for Hansen GFC)
curl -X POST http://localhost:8000/api/metrics \
  -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Polygon","coordinates":[[[77.0,12.0],[78.0,12.0],[78.0,13.0],[77.0,13.0],[77.0,12.0]]]},"year_start":2015,"year_end":2024,"use_hansen":true}'

# Poll async metrics job
curl http://localhost:8000/api/metrics/status/{job_id}
```

### Eco-Friendly Route, Comparison & Pareto Trade-Off (C4, Phases 10–14)

```bash
# Single route (optional preset / forest_weight / use_local_routing)
curl -X POST http://localhost:8000/api/route \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.0,13.2],"infrastructure_type":"road"}'

# 3-preset route comparison (fastest, balanced, greenest) + forest segments + Pareto sweep
curl -X POST http://localhost:8000/api/route/compare \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.0,13.2],"infrastructure_type":"road"}'

# Forest-weight Pareto trade-off sweep (0..20) + automatic knee weight
curl -X POST http://localhost:8000/api/route/tradeoff \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.0,13.2],"infrastructure_type":"road"}'
```

### Two-Year Change Detection (C1)

```bash
curl -X POST http://localhost:8000/api/change \
  -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Polygon","coordinates":[[[77.4,12.8],[77.6,12.8],[77.6,13.0],[77.4,13.0],[77.4,12.8]]]},"year_before":2019,"year_after":2024}'
```

### Boundary Compliance Screening (C2)

```bash
# Buffer fallback mode (1000 m default around alignment)
curl -X POST http://localhost:8000/api/compliance \
  -H "Content-Type: application/json" \
  -d '{"alignment_or_aoi":{"type":"LineString","coordinates":[[77.45,12.85],[77.55,12.95]]},"buffer_width_m":1000,"year_before":2019,"year_after":2024}'
```

### Ecological Impact & Fragmentation Assessment (C3)

```bash
curl -X POST http://localhost:8000/api/impact \
  -H "Content-Type: application/json" \
  -d '{"route_coords":[[77.45,12.85],[77.55,12.95]],"corridor_width_m":1000,"year_before":2019,"year_after":2024}'
```

### Accuracy Assessment Scaffold (M2)

```bash
# With pre-labeled reference & predicted classes (offline-capable)
curl -X POST http://localhost:8000/api/accuracy \
  -H "Content-Type: application/json" \
  -d '{"reference_samples":[1,1,0,0,1],"predicted_labels":[1,0,0,0,1]}'
```

*(For live Hansen GFC sampling via GEE, pass a GeoJSON `FeatureCollection` of real GPS points in `reference_samples` and omit `predicted_labels`.)*

---

## Database Queries (`data/forestwatch.db`)

```bash
# List all states in database
sqlite3 data/forestwatch.db "SELECT name FROM states ORDER BY name;"

# States with cached metrics
sqlite3 data/forestwatch.db "SELECT DISTINCT region_name, method, tree_cover_threshold FROM forest_metrics WHERE region_type='state' ORDER BY region_name;"

# Count cached metrics
sqlite3 data/forestwatch.db "SELECT COUNT(*) FROM forest_metrics;"

# Remaining states (not yet computed)
sqlite3 data/forestwatch.db "SELECT name FROM states WHERE name NOT IN (SELECT DISTINCT region_name FROM forest_metrics WHERE region_type='state') ORDER BY name;"
```

Check cache stats via Python:

```bash
python -c "from scripts.database import get_metrics_stats; print(get_metrics_stats())"
```

---

## Precomputation

Both scripts require `EE_PROJECT` to be set and accept `--dataset hansen|dw` (default: `hansen`).

```bash
# Demo precomputation (16 major states + up to 5 districts each)
python scripts/precompute_demo.py

# Full precomputation (all Indian states + districts)
python scripts/precompute_metrics.py
```

---

## GEE Authentication & Verification

```bash
# First-time OAuth (reads EE_PROJECT from environment)
python init.py

# Quick GEE check (requires EE_PROJECT env var)
python -c "import os, ee; ee.Initialize(project=os.environ['EE_PROJECT']); print('States:', ee.FeatureCollection('FAO/GAUL/2025/level1').filter(ee.Filter.eq('GAUL0_NAME', 'India')).size().getInfo())"
```

---

## Project Structure

```
satelliteDeforestation/
├── scripts/
│   ├── metrics_hansen.py       # Forest metrics & routing cost grid (Hansen GFC)
│   ├── metrics.py              # Legacy Dynamic World metrics helper
│   ├── cost_surface.py         # Composite ecological cost surface
│   ├── route.py                # GEE detour & alternative routing
│   ├── route_local.py          # Local Dijkstra/A* & alternative routes
│   ├── change_detection.py     # C1 Sentinel-2 + Hansen change detection
│   ├── compliance.py           # C2 Boundary compliance screening
│   ├── impact.py               # C3 Fragmentation & ecological risk score
│   ├── accuracy_assessment.py  # M2 Confusion matrix & point sampling
│   ├── database.py             # SQLite WAL cache
│   ├── db_migrate.py           # SQLite -> PostGIS migrator
│   ├── export_tiles.py         # GEE -> GCS COG exporter
│   ├── precompute_metrics.py   # Full precomputation
│   ├── precompute_demo.py      # Demo precomputation
│   └── verify_live_gee_and_screenshots.py # Live GEE calibration & screenshot runner
├── tile_server/
│   └── cache.py                # TTL MapIdCache + TileByteCache
├── webmap/
│   ├── backend/
│   │   └── main.py             # FastAPI backend & PNG tile proxy
│   └── frontend/
│       ├── index.html          # Main HTML
│       ├── style.css           # Styles
│       └── app.js              # Map application
├── database/
│   └── schema.sql              # PostgreSQL + PostGIS schema
├── tests/                      # Offline unit & API tests
├── data/
│   └── forestwatch.db          # Tracked pre-populated SQLite WAL cache (WAL/journal sidecars git-ignored)
└── docs/
    ├── manual-commands.md      # This file
    ├── decisions.md            # Project decisions (D1–D13)
    ├── calibration.md          # Baseline & eco-weight preset calibration (B2, W2)
    ├── boundary_source.md      # M4 boundary source & compliance rules
    ├── local-steps.md          # Local processing log
    ├── accuracy.md             # M2 accuracy methodology
    ├── future_work.md          # Deferred features & research roadmap (R4)
    ├── references.md           # Academic citations, datasets & policy (R5)
    ├── next_inputs.md          # External inputs checklist (B2, W2, R3, M2)
    ├── limitations-analysis.md # Prototype limitations snapshot (2026-12-03)
    └── setup.md                # Setup guide
```

---

## Common Issues

### Tile Layers Fail or Return HTTP 503
**Cause**: `EE_PROJECT` is not set or GEE credentials expired. Tile layers (`/tiles/forest-cover/{z}/{x}/{y}.png`, `/tiles/forest-loss/{z}/{x}/{y}.png`, `/tiles/cost-surface/{z}/{x}/{y}.png`) are proxied server-side via `tile_server/cache.py` (45-min `MapIdCache` + auto-refresh on `401`/`403`).
**Fix**: Set `EE_PROJECT=<your-ee-project-id>`, verify credentials (`python init.py` or `GOOGLE_APPLICATION_CREDENTIALS`), and restart the backend.

### `ModuleNotFoundError: No module named 'ee'`
**Fix**: Activate `.venv` or invoke `.venv` Python directly (`.\.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Linux/macOS) after `pip install -r requirements.txt`.

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `EE_PROJECT` | *(Required)* | Google Cloud project ID for Earth Engine (no hardcoded fallback) |
| `GOOGLE_APPLICATION_CREDENTIALS` | — | Path to GCP service account JSON key |
| `FORESTWATCH_DB_PATH` | `data/forestwatch.db` | Override SQLite cache path |
| `FORESTWATCH_CORS_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | Allowed CORS origins |
| `FORESTWATCH_HOST` | `127.0.0.1` | Bind host for `python -m webmap.backend.main` |
| `FORESTWATCH_PORT` | `8000` | Bind port for `python -m webmap.backend.main` |
| `DATABASE_URL` | — | PostgreSQL + PostGIS DSN for `scripts/db_migrate.py` |
| `GCS_BUCKET` | — | Target GCS bucket for `scripts/export_tiles.py` |
