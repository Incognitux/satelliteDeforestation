# Setup Guide

## Prerequisites

- Python `3.10+` (`pyproject.toml`, tested on Python `3.14`)
- Google Cloud project with Earth Engine API enabled
- Earth Engine account registered (https://earthengine.google.com/)

## Installation

1. Clone the repository and create a virtual environment:

   ```bash
   git clone https://github.com/Incognitux/satelliteDeforestation.git
   cd satelliteDeforestation
   python -m venv .venv
   ```

2. Activate the virtual environment:

   - **Windows (PowerShell):**
     ```powershell
     .\.venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS (bash/zsh):**
     ```bash
     source .venv/bin/activate
     ```

3. Install dependencies:

   ```bash
   # Core runtime + FastAPI web backend dependencies
   pip install -r requirements.txt

   # Optional: install as editable package (or with dev/web extras from pyproject.toml)
   pip install -e .
   # pip install -e ".[dev,web]"
   ```

## Earth Engine Authentication

`EE_PROJECT` must be set in your environment before running `init.py` or starting the backend (there is no hardcoded project ID fallback).

### First time (local development via OAuth)

- **Windows (PowerShell):**
  ```powershell
  $env:EE_PROJECT="<your-gcp-project-id>"
  python init.py
  ```
- **Linux / macOS (bash):**
  ```bash
  export EE_PROJECT="<your-gcp-project-id>"
  python init.py
  ```

This opens a browser for OAuth authorization and caches credentials locally.

### Using a service account (for server/backend)

1. Create a service account in Google Cloud Console and grant Earth Engine access
2. Download the JSON key (never commit it to git)
3. Set environment variables:
   - **Windows (PowerShell):**
     ```powershell
     $env:GOOGLE_APPLICATION_CREDENTIALS="C:\path\to\key.json"
     $env:EE_PROJECT="<your-gcp-project-id>"
     ```
   - **Linux / macOS (bash):**
     ```bash
     export GOOGLE_APPLICATION_CREDENTIALS="/path/to/key.json"
     export EE_PROJECT="<your-gcp-project-id>"
     ```

## Running the Backend & Offline Tests

Start the FastAPI web server (serves the frontend at `http://localhost:8000`). Live GEE routes (`/api/route`, `/api/route/compare`, `/api/route/tradeoff`), `/tiles/*` proxies, and live `/api/metrics` jobs require `EE_PROJECT` (and GEE credentials) in your environment; cached state/district boundaries (`/api/states`, `/api/districts`) and `/health` work even before GEE is initialized:

```bash
python -m webmap.backend.main
```

Run the test suite (**68 tests total**: 67 offline unit, security, calibration, harness, and API wiring tests pass with mocked Earth Engine without `EE_PROJECT`; 1 optional live GEE smoke test `test_live_gee_kochi_tuticorin_calibration_smoke` skips cleanly when `EE_PROJECT` is unset):

```bash
python -m unittest discover -s tests -v
```

### Code Quality & Verification Checks

```bash
# Lint (E, F, W rules in pyproject.toml)
ruff check .

# Type-check infrastructure & GEE pipeline imports
mypy scripts/database.py scripts/db_migrate.py scripts/export_tiles.py scripts/verify_live_gee_and_screenshots.py scripts/route.py scripts/route_local.py tile_server --ignore-missing-imports

# Bytecode & frontend JS syntax checks
python -m compileall -q scripts tile_server webmap/backend init.py tests
node --check webmap/frontend/app.js
```

> **Contributor note on `mypy` + `earthengine-api`:** `pyproject.toml` enables `warn_return_any = true` and `disallow_untyped_defs = true`. Use `typing.cast(ee.Image / ee.Geometry, ...)` when returning `ee` expressions (`@accept_opt_prefix` methods and `.clip()`), guard `.getInfo()` against `None`, and pass integer `maxPixels=1_000_000_000` (not `1e9`).

## Running the GEE Check Notebook

```bash
jupyter notebook notebooks/00_gee_check.ipynb
```

Remember to clear notebook outputs before committing.

## Project Structure

```
scripts/      # Reusable GEE/Python processing steps (metrics, routing, C1-C3, M2, D1, T1)
tile_server/  # Thread-safe TTL MapIdCache & TileByteCache for proxied PNG tiles
webmap/       # Interactive map report (FastAPI backend + Vanilla JS/Leaflet frontend)
database/     # PostgreSQL + PostGIS schema (schema.sql)
tests/        # Offline unit & API tests
data/         # Small inputs + tracked SQLite cache (forestwatch.db; WAL/journal sidecars git-ignored)
docs/         # Decisions, setup, boundary rules, local steps, CLI reference
notebooks/    # Exploration and analysis (keep outputs cleared)
```

## Key Conventions

- **GEE first** — Always try Google Earth Engine before local processing (document any local step in `docs/local-steps.md`)
- **No hardcoded study areas or project IDs** — All pipeline functions take AOI as a parameter; read `EE_PROJECT` from the environment
- **Area in hectares** — Report canopy cover areas in hectares (`ha`), state CRS (`EPSG:4326`) and resolution, and never word outputs as tree counts
- **Credentials never committed** — Use environment variables or untracked local config

## Troubleshooting

### "Earth Engine service is currently unavailable" / `EE_PROJECT` not set
- Ensure `EE_PROJECT` is exported in the same terminal session before starting `python -m webmap.backend.main` or `python init.py`.
- Verify `GOOGLE_APPLICATION_CREDENTIALS` points to a valid service account JSON, or re-run `python init.py` to refresh OAuth tokens.

### "EE Exception: User memory limit exceeded"
- Reduce image collection size (filter by date, bounds, cloud cover)
- Use `.reduceRegion()` with appropriate scale instead of exporting large images

### Module import errors
- Ensure virtual environment is activated (`.\.venv\Scripts\Activate.ps1` on Windows PowerShell, `source .venv/bin/activate` on Linux/macOS)
- Reinstall runtime dependencies: `pip install -r requirements.txt`
