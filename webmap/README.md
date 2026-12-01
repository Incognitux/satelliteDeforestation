# Webmap — Interactive Map Report

Frontend + backend for the interactive forest monitoring map.

## Structure (to be decided in D3)

- `frontend/` — React/Vue/Svelte app (TBD)
- `backend/` — Python/FastAPI/Flask (TBD) serving tile endpoints and API

## Endpoints needed

- `GET /tiles/forest-cover/{z}/{x}/{y}` — Forest cover tile layer for India (task L2)
- `GET /api/metrics?geometry=...&year_start=...&year_end=...` — Forest metrics for any region (task S3)
- `GET /api/states` — State boundaries as GeoJSON (task S1)
- `GET /api/cities?state=...` — City boundaries for a state (task C1)
- `POST /api/route` — Least-cost path between two points (task R3)

## Map features (from AGENTS.md)

- Landing page: India forest cover map
- State click → highlight + left pane with 10-year trend
- City hover → tooltip with name and forest cover area
- City click → same left pane as state
- Search box in left pane (states + cities)
- Custom polygon draw tool for AOI
- Start/destination picker for eco-friendly route
- Interactive report: toggleable layers with area figures