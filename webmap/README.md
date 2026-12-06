# Webmap — Interactive Map Report

Frontend and backend for the interactive India forest cover monitoring and eco-friendly routing application.

## Structure (per `docs/decisions.md` D3 & D7)

- `frontend/` — Vanilla HTML/CSS/JS + Leaflet (`index.html`, `style.css`, `app.js`, Leaflet loaded via CDN)
- `backend/` — FastAPI server (`main.py`) serving REST endpoints, bounded async jobs, and server-side proxied PNG tiles (`tile_server/cache.py`)

## Implemented Endpoints

- `GET /health` — Health check and `ee_initialized` status
- `GET /api/cache/stats` — SQLite cache and `TileServerCache` utilization stats
- `GET /api/states` — State boundaries as GeoJSON (`FAO/GAUL/2025/level1`, pre-compressed gzip support)
- `GET /api/districts?state=...` — District boundaries for a state (`FAO/GAUL/2025/level2`, gzip support)
- `POST /api/metrics` / `GET /api/metrics` — Forest metrics for a named region or geometry (`use_hansen=True` default)
- `GET /api/metrics/status/{job_id}` — Poll bounded async metrics job (`MAX_JOBS=500`, `3600s` TTL)
- `POST /api/route` — Least-cost eco-friendly route, direct comparison, and alternative routes (`C4`)
- `POST /api/change` — Two-year Sentinel-2 + Hansen clearing and linear road-like patch detection (`C1`)
- `POST /api/compliance` — Clearing comparison against `approved_boundary` or `buffer_fallback` (`C2`)
- `POST /api/impact` — Forest loss, fragmentation indicators, WDPA/ecoregion crossings & ecological risk score (`C3`)
- `POST /api/accuracy` — Confusion matrix & accuracy metrics on user-supplied reference samples (`M2`)
- `GET /tiles/forest-cover/{z}/{x}/{y}.png` — Server-side proxied Hansen forest cover PNG tiles (`T1`)
- `GET /tiles/forest-loss/{z}/{x}/{y}.png` — Server-side proxied Hansen annual forest loss PNG tiles (`T1`)
- `GET /tiles/cost-surface/{z}/{x}/{y}.png` — Server-side proxied composite cost surface PNG tiles (`T1`)

## Map Features

- Landing page: India forest cover map with OSM Humanitarian basemap
- State/district click & hover: highlights boundary and opens left pane with forest metrics and 10-year trend (`2015–2024`)
- Search box in left pane (`states` + `districts`)
- **Change Detection panel (C1)** in left pane (`Detect Clearings & Roads`) with toggleable `Detected Clearings` overlay
- **Route tool (C4)**: start/destination picker, road/railway selector, eco vs. direct vs. alternative routes
- **Impact & Compliance Review panel (C2 & C3)** in route pane: configurable buffer width (`500 m`, `1000 m` default, `2000 m`), optional `approved_boundary` GeoJSON upload/paste, ecological impact & fragmentation breakdown, and clearing compliance screening
- **Layer control**: toggleable base map, forest cover, forest loss, detected clearings, state/district boundaries, and eco/direct/alternative route layers

*(Note: Custom free-form polygon drawing (`A1–A3`) is PAUSED per `AGENTS.md`.)*
