# Scripts — Reusable GEE/Python Processing Steps

This directory contains reusable processing functions that are:
- Called from notebooks for exploration
- Called from the webmap backend for production

## Convention

- Each file is a self-contained module with a clear purpose
- Functions take AOI (geometry) and parameters explicitly — no global state
- Docstrings note whether the function runs in GEE or locally (and if local, why)
- Returns are serialisable (numbers, dicts, small FeatureCollections) — no large rasters

## Planned modules

- `metrics.py` — Forest metrics for any region and year range (task S3)
- `cost_surface.py` — Ecological cost surface for routing (task R2)
- `route.py` — Least-cost path computation (task R3)
- `change_detection.py` — Two-year forest change maps (task M1)
- `compliance.py` — Boundary comparison and flagging (tasks A3, M4)
- `impact.py` — Impact indicators and ecological risk score (task M5)