# Data — Small Inputs & Local SQLite Cache

Large rasters stay in GEE or are git-ignored (see `.gitignore`).

## What is stored here

- `forestwatch.db` — Pre-populated local SQLite database (`WAL` mode; **tracked in git** with `38` Indian states, `237` districts, and `77` cached metrics: `76` `dynamic_world` and `1` `hansen_gfc`). WAL/journal sidecars (`*.db-wal`, `*.db-shm`, `*.db-journal`) and `*.log` files are git-ignored. Stores cached `states`, `districts`, and `forest_metrics` (keyed by `method` and `tree_cover_threshold`) for fast repeat queries (`scripts/database.py`), and serves as the source for `scripts/db_migrate.py`.
- Small reference vectors (official project boundaries, sample GPS validation points) — preferably as GeoJSON/CSV
- Configuration files for test/demo runs
- Lookup tables, CSV files with metadata

## What does NOT go here

- Satellite imagery (stays in GEE)
- Large raster outputs (stay in GEE / GCS via `scripts/export_tiles.py`)
- Model checkpoints or credentials/keys
- Any tracked file `> 10 MB`

## Recommended Subdirectories for Small Inputs

```
data/
├── forestwatch.db                # Tracked SQLite WAL cache (WAL/journal sidecars git-ignored)
├── boundaries/                   # Optional small reference/approved boundary GeoJSONs
├── config/                       # Optional test AOIs or pinned parameter configs
└── reference/
    └── validation_points.csv     # Real ground-truth GPS points for accuracy assessment (M2)
```
