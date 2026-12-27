# Local Processing Steps Log

Every local processing step must be recorded here with the reason GEE was not viable.
Per AGENTS.md: "Never pull large rasters to the local machine. If a local step is needed, bring down only the small reduced result (numbers, small vectors)."

## Table

| Step | Description | Reason GEE Not Viable | Date | Approver |
|------|-------------|----------------------|------|----------|
| Local Dijkstra/A* Routing (`scripts/route_local.py`) | Export a small corridor cost grid from GEE (`scripts/metrics_hansen.py:export_cost_grid_for_routing`, optionally multi-band via `include_components=True`) and run shortest-path Dijkstra/A*, 3-preset comparison, and Pareto weight sweeps locally (`scripts/route_local.py`) for routes with `use_local_routing=True` (adaptive scale keeps pixel count under `220,000`). | 1. **`sampleRectangle` pixel cap:** GEE `sampleRectangle` enforces a hard `262,144`-pixel limit (`max_pixels=262144`, `scripts/route_local.py:324`), restricting direct grid extraction to bounded corridors.<br>2. **GEE `cumulativeCost` limitations:** GEE `ee.Image.cumulativeCost` (`scripts/route.py`) hits a ~`100 km` distance/memory limit, lacks native backlink path reconstruction in the MVP pipeline (forcing `least_cost_path_gee` to fall back to `create_detour_route`), and cannot express engineering constraints (`max_gradient_deg`, `diagonal_movement`, barrier layers) or multi-weight Pareto sweeps (`forest_weight = 0..20`) without repeated GEE round-trips. | 2026-12-07 | Antigravity (Wave 1–4; pending team review) |

## Entry Details

### 1. Local Dijkstra/A* Routing (`scripts/route_local.py`)

- **GEE / Local Boundary:**
  - **Runs in GEE (`scripts/metrics_hansen.py:505-677`, `export_cost_grid_for_routing`):** Builds continuous forest canopy cost (`UMD/hansen/global_forest_change_2025_v1_13`, `1–5` below `30%`, `30–100` at/above `30%`), WDPA protected-area penalty (`WCMC/WDPA/current/polygons`), JRC surface water penalty (`JRC/GSW1_4/GlobalSurfaceWater`), and SRTM terrain slope (`USGS/SRTMGL1_003`, `ee.Terrain.slope()`) at adaptive `routing_scale` (`EPSG:4326`, keeping pixel counts under `220,000` via `_compute_adaptive_corridor`), clipped to the route bounding corridor. With `include_components=True` and `include_slope=True`, builds a 5-band lazy image (`['cost', 'slope', 'forest_cost', 'protected_cost', 'water_cost']`) where `'forest_cost'` stores excess cost `>= 0` (`forest_cost - 1.0`) for clean local weight recomposition.
  - **Data Transferred Locally (`scripts/route_local.py:324-420`, `create_cost_grid_from_gee`):** Transfers the bounded `np.float32` array(s) (`'cost'` plus optional `'slope'`, `'forest_cost'`, `'protected_cost'`, `'water_cost'` when `include_components=True`) in a **single** `cost_image.sampleRectangle(region=geometry, defaultValue=1).getInfo()` call. If estimated pixels exceed `max_pixels=262144`, `create_cost_grid_from_gee` automatically increases `effective_scale` (10% safety buffer, capped at `2000` m) and reprojects in `EPSG:4326` prior to sampling.
  - **Runs Locally (`scripts/route_local.py`, `dijkstra_shortest_path`, `compute_route_local`, `compute_preset_routes`, `compute_tradeoff_sweep`, `find_knee_weight`):** Executes 8-connected Dijkstra/A* (`RoutingConfig`, `INFRASTRUCTURE_CONFIGS` for `road`, `rail`/`railway`, `pipeline`, `transmission`) and `smooth_path` on the single fetched `CostGrid`. For `/api/route/compare` and `/api/route/tradeoff`, `compute_preset_routes` (`scripts/route_local.py:1500-1630`), `compute_tradeoff_sweep` (`scripts/route_local.py:1394-1445`), and `find_knee_weight` (`scripts/route_local.py:1448-1497`) recompose component costs locally across `ROUTE_PRESETS` (`fastest`, `balanced`, `greenest`) and `DEFAULT_TRADEOFF_WEIGHTS = [0, 0.5, 1, 2, 3, 5, 7, 10, 15, 20]` with **zero additional GEE calls**.
- **Fallback:** In `webmap/backend/main.py`, `/api/route` runs `compute_route_local` when `use_local_routing=True` and falls back to `generate_alternative_routes_gee` on error/local fallback or when `use_local_routing=False` (`compute_route_gee_hansen` also exists in `scripts/route_local.py:1639` as a standalone GEE helper). If `sampleRectangle` or local pathfinding fails inside `compute_route_local`, it returns a straight-line fallback (`method='local_dijkstra_fallback'`), which triggers the GEE detour fallback in `main.py`. For `/api/route/compare`, `_build_gee_compare_fallback` provides a GEE detour comparison if local grid fetch fails.

## Guidelines for adding entries

1. **Try GEE first** — Document what you attempted in GEE and what limit/error you hit
2. **Minimize data transfer** — Only bring down reduced results (numbers, small vectors, statistics)
3. **Keep it separate** — Local steps live in separate modules under `scripts/` with clear docstrings
4. **Get approval** — Ask the team before adding a local step
