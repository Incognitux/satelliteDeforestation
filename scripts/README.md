# Scripts — Reusable GEE/Python Processing Modules

This directory contains reusable processing modules that are:
- Called from notebooks for exploration
- Called from `webmap/backend/main.py` or CLI utilities

## Conventions

- Each file is a self-contained module with a clear purpose
- Functions take AOI (geometry) and parameters explicitly — no hardcoded study areas or GEE project IDs
- Docstrings note whether each function runs in GEE or locally (and why if local — see [`../docs/local-steps.md`](../docs/local-steps.md))
- Returns are serialisable (numbers, dicts, small FeatureCollections, bounded routing grids) — no large rasters pulled locally

## Implemented Modules

- [`metrics_hansen.py`](metrics_hansen.py) — Primary Hansen GFC v1.13 (`30%` canopy threshold, `0.5 ha` MMU) forest metrics and bounded routing cost-grid export (`M1`, `M3`)
- [`metrics.py`](metrics.py) — Legacy Dynamic World (`GOOGLE/DYNAMICWORLD/V1`) metrics helper (`use_hansen=False` fallback)
- [`cost_surface.py`](cost_surface.py) — Multi-factor ecological cost surface combining forest cover, historical loss, WDPA protected areas, JRC surface water, and SRTM terrain slope (`M3`)
- [`route.py`](route.py) — GEE direct route, perpendicular detour routing, and `>= 100 km` alternative route generation (`R2`, `C4`)
- [`route_local.py`](route_local.py) — Local 8-connected Dijkstra/A* solver, engineering gradient enforcement, cost-aware path smoothing, and corridor-penalized alternative routes for `< 100 km` corridors (`R3`, `C4`)
- [`change_detection.py`](change_detection.py) — Two-year Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`) NDVI + Hansen GFC clearing and linear road-like patch detection (`C1`)
- [`compliance.py`](compliance.py) — Clearing comparison against `approved_boundary` or `buffer_fallback` (`1000 m` default) with explicit review disclaimers (`C2`, `M4`)
- [`impact.py`](impact.py) — Forest loss, `connectedComponents` fragmentation indicators, WDPA/RESOLVE ecoregion crossings, and composite ecological risk score (`C3`)
- [`accuracy_assessment.py`](accuracy_assessment.py) — Confusion matrix, producer's/user's accuracy, Cohen's kappa, and GEE `sampleRegions` scaffold (`M2`)
- [`database.py`](database.py) — SQLite WAL persistence and thread-safe in-memory boundary caches (`D1`)
- [`db_migrate.py`](db_migrate.py) — SQLite to PostgreSQL + PostGIS migration CLI (`--dry-run` supported) (`D1`)
- [`export_tiles.py`](export_tiles.py) — GEE batch export to Cloud Optimized GeoTIFFs in GCS (`--dry-run` supported) (`T1`)
- [`precompute_demo.py`](precompute_demo.py) — Pre-computes metrics for 16 demo states and up to 5 districts each (`--dataset hansen|dw`)
- [`precompute_metrics.py`](precompute_metrics.py) — Full precomputation across all Indian states and districts (`--dataset hansen|dw`)
