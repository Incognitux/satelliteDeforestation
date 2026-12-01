# ForestWatch — Project Skeleton

## Directory structure

- `scripts/` — Reusable GEE/Python processing steps (called from notebooks and web app)
- `notebooks/` — Exploration and analysis, one purpose per notebook
- `webmap/` — Interactive map report (frontend + backend)
- `data/` — Small inputs only; large rasters stay in GEE or git-ignored
- `docs/` — Decisions, setup guides, local-steps log, accuracy notes

## Quick start

1. Create and activate the virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e .
   ```

2. Authenticate to Earth Engine (first time only):
   ```bash
   python init.py
   ```

3. Run the GEE check notebook:
   ```bash
   jupyter notebook notebooks/00_gee_check.ipynb
   ```

## Key conventions

- **GEE first** — Always try Google Earth Engine before local processing. Local steps are logged in `docs/local-steps.md` with the reason GEE was not viable.
- **No hardcoded study areas** — All pipeline functions take the AOI as a parameter. Demo/test AOIs go in clearly labelled config or test files.
- **Area in hectares** — Report areas in hectares; state the CRS and resolution used.
- **Credentials never committed** — Earth Engine credentials and project IDs must never be committed. Read them from environment or local config.

## Reference

See `AGENTS.md` for full project guidance and `TASKS.md` for the task breakdown.