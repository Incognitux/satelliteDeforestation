# Local Processing Steps Log

Every local processing step must be recorded here with the reason GEE was not viable.
Per AGENTS.md: "Never pull large rasters to the local machine. If a local step is needed, bring down only the small reduced result (numbers, small vectors)."

## Table

| Step | Description | Reason GEE Not Viable | Date | Approver |
|------|-------------|----------------------|------|----------|
| Local Dijkstra/A* Routing (`scripts/route_local.py`) | Export a small corridor cost grid from GEE (`scripts/metrics_hansen.py:export_cost_grid_for_routing`) and run shortest-path Dijkstra/A* locally (`scripts/route_local.py:compute_route_local`) for routes `< 100 km`. | 1. **`sampleRectangle` pixel cap:** GEE `sampleRectangle` enforces a hard `262,144`-pixel limit (`max_pixels=262144`, `scripts/route_local.py:124`), restricting direct grid extraction to narrow corridors (`buffer_km=2` at `routing_scale=100` m).<br>2. **GEE `cumulativeCost` limitations:** GEE `ee.Image.cumulativeCost` (`scripts/route.py:117-170`) hits a ~`100 km` distance/memory limit, lacks native backlink path reconstruction in the MVP pipeline (forcing `least_cost_path_gee` to fall back to `create_detour_route`), and cannot express engineering constraints (`max_gradient_deg`, `min_curve_radius_m`, `diagonal_movement`, barrier layers). | 2026-12-06 | Antigravity (Wave 1; pending team review) |

## Entry Details

### 1. Local Dijkstra/A* Routing (`scripts/route_local.py`)

- **GEE / Local Boundary:**
  - **Runs in GEE (`scripts/metrics_hansen.py:417-499`, `export_cost_grid_for_routing`):** Builds the forest mask (`UMD/hansen/global_forest_change_2025_v1_13`, cost `1` non-forest to `100` forest) and optional terrain slope cost for rail (`USGS/SRTMGL1_003`, `ee.Terrain.slope`), reduces resolution via `ee.Reducer.mode()` to `routing_scale=100` m (11× fewer pixels than 30 m native), clips to a `buffer_km=2` (2 km) bounding corridor around the start–end `LineString`, and casts to `float32` (`cost_surface.toFloat().unmask(1)`).
  - **Data Transferred Locally (`scripts/route_local.py:120-216`, `create_cost_grid_from_gee`):** Transfers only a single `np.float32` `'cost'` 2D array via `cost_image.sampleRectangle(region=geometry, defaultValue=1, properties=['cost'])`. If estimated pixel count exceeds `max_pixels=262144`, `create_cost_grid_from_gee` automatically increases `effective_scale` (with a 10% safety buffer, capped at `500` m) and reprojects in `EPSG:4326` prior to sampling.
  - **Runs Locally (`scripts/route_local.py:219-398, 521-600`, `dijkstra_shortest_path`, `compute_route_local`):** Executes 8-connected Dijkstra/A* (`RoutingConfig`), converts pixel indices back to `[lon, lat]`, applies `smooth_path`, and returns a GeoJSON `LineString` + distance/cost summary. Invoked by `webmap/backend/main.py:397-418` only when `distance_km < 100`.
- **Fallback:** If `sampleRectangle` or local pathfinding fails, `compute_route_local` falls back to a straight line (`method='local_dijkstra_fallback'`), and `webmap/backend/main.py:466-475` uses `compute_route_gee_hansen` (GEE detour) for routes `>= 100 km`.

## Guidelines for adding entries

1. **Try GEE first** — Document what you attempted in GEE and what limit/error you hit
2. **Minimize data transfer** — Only bring down reduced results (numbers, small vectors, statistics)
3. **Keep it separate** — Local steps live in separate modules under `scripts/` with clear docstrings
4. **Get approval** — Ask the team before adding a local step