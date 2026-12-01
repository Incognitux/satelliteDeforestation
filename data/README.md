# Data — Small Inputs Only

Large rasters stay in GEE or are git-ignored (see `.gitignore`).

## What goes here

- Small reference vectors (boundaries, sample points) — preferably as GeoJSON
- Configuration files for test/demo runs
- Lookup tables, CSV files with metadata

## What does NOT go here

- Satellite imagery (stay in GEE)
- Large raster outputs
- Model checkpoints
- Anything > 10 MB

## Example structure

```
data/
├── boundaries/
│   ├── india_states.geojson      # If we cache a simplified version
│   └── ...
├── config/
│   ├── test_aois.json            # Named test areas for development
│   └── sentinel2_params.json     # Pinned collection, dates, cloud mask settings
└── reference/
    └── validation_points.csv     # For accuracy assessment (task M2)
```