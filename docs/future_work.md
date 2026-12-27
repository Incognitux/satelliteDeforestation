# Future Work & Research Roadmap

**Project:** ForestWatch (BMSIT&M Environmental Science Project BCSP508, Batch 39, 2026–27)  
**Scope:** India only (`[68.0, 6.0, 98.0, 38.0]`, `EPSG:4326`, areas reported in hectares (`ha`))  
**Related Docs:** [`references.md`](references.md) · [`decisions.md`](decisions.md) · [`limitations-analysis.md`](limitations-analysis.md) · [`local-steps.md`](local-steps.md) · [`boundary_source.md`](boundary_source.md)

---

## Context

ForestWatch is an Earth Engine–first prototype combining **Hansen Global Forest Change (`UMD/hansen/global_forest_change_2025_v1_13`, 30 m)**, **Sentinel-2 (`COPERNICUS/S2_SR_HARMONIZED`, 10 m)**, **SRTM (`USGS/SRTMGL1_003`, 30 m)**, **WDPA (`WCMC/WDPA/current/polygons`)**, **JRC Global Surface Water (`JRC/GSW1_4/GlobalSurfaceWater`, 30 m)**, and **RESOLVE Ecoregions (`RESOLVE/ECOREGIONS/2017`)** to screen forest cover, change, boundary compliance, and eco-friendly linear infrastructure routes (`road`, `rail`/`railway`, `pipeline`, and `transmission`).

Because server-side GEE `ee.Image.cumulativeCost` cannot express engineering constraints or generate corridor-penalized alternatives beyond ~100 km, local routing (`use_local_routing=True` in `webmap/backend/main.py`) pulls a bounded `float32` grid (`<= 262,144` pixels via `sampleRectangle` at adaptive `100–500 m` resolution, capped at `2000 m`) to run local 8-connected Dijkstra/A* (`scripts/route_local.py`, documented in [`local-steps.md`](local-steps.md)). When `use_local_routing=False` or local grid routing errors/falls back, `main.py` falls back to GEE detour routing (`generate_alternative_routes_gee`; `compute_route_gee_hansen` also exists in `scripts/route_local.py:1639` as a standalone GEE helper).

The sections below document known modeling limitations and the research/engineering directions required to move from a screening prototype to field-grade infrastructure planning.

---

## 1. Forest Tiers & Ecological Weighting

### Current Baseline
- Standardized on a `30%` canopy threshold (`DEFAULT_TREE_COVER_THRESHOLD = 30`, `treecover2000 >= 30` and `datamask == 1`) with a `0.5 ha` minimum mapping unit and `2`-year persistence filter (`scripts/metrics_hansen.py`).
- `export_cost_grid_for_routing` assigns continuous canopy costs (`1–5` below `30%`, `30–100` at/above `30%`), supplemented by WDPA protected-area penalties and RESOLVE ecoregion masks (`scripts/cost_surface.py`).
- **Limitation:** Tree canopy percentage alone does not distinguish primary/intact native forests from commercial monoculture plantations, orchards, agroforestry, or degraded secondary growth. Biodiversity richness, species endemicity, and formal Indian forest density tiers are not represented.

### Planned Enhancements
1. **Canopy & Structural Tiering:** Separate primary/intact forest, secondary/degraded canopy, and plantations using multi-seasonal Sentinel-2 spectral-temporal metrics, SAR backscatter, and national forest-type classifications (e.g., Forest Survey of India density classes: Very Dense Forest `>= 70%`, Moderately Dense `40–70%`, Open Forest `10–40%`).
2. **Biodiversity & Endemicity Layers:** Incorporate species richness, endemic habitat ranges, and verified national wildlife corridor layers beyond `WCMC/WDPA/current/polygons` and coarse `RESOLVE/ECOREGIONS/2017` polygons.
3. **Multi-Criteria Ecological Weighting:** Adopt structured, stakeholder-calibrated ecological and socioeconomic resistance categories following the linear infrastructure route planning framework of Wu & Li (2022) (see [`references.md`](references.md)).

---

## 2. Bridge & Tunnel Mitigation

### Current Baseline
- Surface water (`JRC/GSW1_4/GlobalSurfaceWater` occurrence `>= 20%`), protected areas (`WCMC/WDPA/current/polygons`), and steep SRTM terrain (`USGS/SRTMGL1_003`) are modeled strictly as 2D surface traversal penalties or hard barriers (`enforce_max_gradient = True` in `scripts/route_local.py`).
- **Limitation:** The router cannot evaluate whether building an elevated viaduct/bridge or boring a tunnel is ecologically and economically preferable to a long surface detour or forest clearing.

### Planned Enhancements
1. **Grade-Separated Crossing States:** Extend the local graph search (`scripts/route_local.py`) with vertical/structure state transitions (`surface`, `bridge/viaduct`, `tunnel`) so crossings over rivers, steep ridges, and designated wildlife corridors remain traversable via mitigated engineering structures rather than hard blocks or surface clearings.
2. **Capital vs. Ecological Cost Trade-Off:** Model construction cost multipliers (per-kilometre tunnel boring and viaduct costs vs. surface earthwork and compensatory afforestation) alongside reduced surface habitat fragmentation.
3. **Wildlife Crossing Standards:** Align structure placement, span length, and clearance criteria with the Wildlife Institute of India guidelines (*Eco-friendly Measures to Mitigate Impacts of Linear Infrastructure on Wildlife*, WII, 2016; see [`references.md`](references.md)) for animal underpasses, overpasses/eco-ducts, and elevated viaducts.

---

## 3. Engineering Gradient & Curvature Limits

### Current Baseline
- `INFRASTRUCTURE_CONFIGS` in `scripts/route_local.py` sets `max_gradient_deg = 30.0` / `corridor_width_m = 60.0` for `road`, `2.0°` / `30.0 m` for `rail` (`railway`), `25.0°` / `20.0 m` for `pipeline`, and `35.0°` / `40.0 m` for `transmission`.
- `RoutingConfig` in `scripts/route_local.py` defines `min_curve_radius_m = 100.0` and `enforce_curve_radius = False` ("Reserved for future curvature checks").
- **Limitations:**
  - `dijkstra_shortest_path` filters by pixel-level terrain slope (`ee.Terrain.slope()`) at `100–500 m` adaptive resolution rather than true longitudinal grade along the path azimuth.
  - Horizontal curve radius is not enforced during pathfinding (`enforce_curve_radius = False`), and `100 m` pixel spacing cannot accurately resolve rail curve transitions (typically `300–600 m+` minimum radius).
  - Vertical profile optimization (cut-and-fill balance) and switchback/spiral climbs for steep ghats or Himalayan terrain are not modeled.
  - GEE `sampleRectangle` enforces a `262,144`-pixel cap, forcing adaptive downsampling (`100–500 m` in `_compute_adaptive_corridor`, capped at `2000 m` in `create_cost_grid_from_gee`) or GEE detour fallback (`generate_alternative_routes_gee`) if local grid extraction fails.

### Planned Enhancements
1. **Directional Grade & Cut/Fill Profiles:** Compute elevation change along candidate edges (`delta_z / edge_length`) from SRTM (`USGS/SRTMGL1_003`) and incorporate cut-and-fill earthwork volume estimates into edge weights.
2. **Curvature-Constrained Pathfinding:** Activate `enforce_curve_radius` via heading-augmented A* state spaces or Dubins/clothoid spline smoothing to enforce infrastructure-specific minimum curve radii for `rail` and high-speed `road` alignments.
3. **Switchbacks & Hierarchical Routing:** Support automated switchback generation on high-relief slopes and replace the single-grid `262,144`-pixel `sampleRectangle` bottleneck with tiled or multi-resolution corridor routing (subject to [`local-steps.md`](local-steps.md) review).

---

## 4. Landscape Fragmentation Metrics

### Current Baseline
- `scripts/impact.py` (Task C3) computes post-routing fragmentation indicators on GEE servers inside the route corridor (`30 m`, `EPSG:4326`, areas in `ha`): `patches_before`, `patches_after`, `patches_created`, `mean_patch_size_before_ha`, `mean_patch_size_after_ha`, and `mean_patch_size_delta_ha` via `connectedComponents(connectedness=ee.Kernel.square(1), maxSize=256)`, contributing up to `25/100` points in `_compute_ecological_risk_score`.
- **Limitations:**
  - Fragmentation is evaluated only *after* a route is chosen; pixel-additive Dijkstra/A* cannot distinguish bisecting a contiguous core forest patch from skirting its periphery.
  - Edge effects (microclimate alteration, invasive species, human access zones along the clearing perimeter) and landscape-scale connectivity metrics such as **effective mesh size ($m_{\text{eff}}$)** are not computed.
  - `ee.Image.connectedComponents(..., maxSize=256)` truncates very large contiguous patches (`impact.py` falls back to treating zero-count large contiguous areas as `1` patch).

### Planned Enhancements
1. **Core-Area & Edge-Effect Costing:** Weight interior forest pixels higher than existing forest edges (via morphological erosion or Euclidean distance-to-edge transforms in GEE) so least-cost paths naturally hug existing edges instead of splitting core habitat.
2. **Fragmentation-Aware Objective Function:** Incorporate effective mesh size ($m_{\text{eff}}$), perimeter-area ratio, and edge-zone area (`ha`) into both post-route impact scoring (`scripts/impact.py`) and multi-objective Pareto route selection (Zhang et al., 2020; Yang et al., 2014; see [`references.md`](references.md)).
3. **Improved Patch Connectivity on GEE:** Evaluate vectorization or hierarchical tiling for large forest complexes that exceed the `maxSize=256` `connectedComponents` limit.

---

## 5. Deferred Features & Backlog

Several scoped features in [`TASKS.md`](../TASKS.md) and [`decisions.md`](decisions.md) are intentionally deferred or paused outside the current prototype:

| Item | Status | Description & Rationale |
|---|---|---|
| **Existing Road/Rail Corridor Reuse** (Phase 15, `E1–E8`) | Deferred (feasibility-gated) | Query OpenStreetMap (`highway=motorway\|trunk\|primary\|secondary`, `railway=rail` via Overpass API or Geofabrik extracts), rasterise onto the routing grid with discounted traversal cost (`0.2–0.5x`), benchmark Dijkstra latency, and report `% of route on existing corridors` to favor brownfield widening over greenfield clearing. |
| **Custom Draw Select** (Phase 6, `A1–A3`) | Paused | Free-form polygon drawing, editing, and boundary compliance comparison on the map UI. Paused per `AGENTS.md` to keep study areas bounded to route corridors and FAO GAUL states/districts. |
| **Named Ecological Regions Search** (Phase 3, `S4`) | Deferred (`D13`) | Searching everyday physiographic names (e.g., Western Ghats, northern plains). Deferred in [`decisions.md`](decisions.md) (`D13`) because `RESOLVE/ECOREGIONS/2017` encodes biodiversity ecoregions rather than commonly defined geographic regions. |
| **Pareto Trade-Off Sweep & Knee-Point Selection** (Phases 10–14) | Implemented (offline verified; live tuning pending) | `compute_preset_routes`, `compute_tradeoff_sweep`, and `find_knee_weight` are implemented across `/api/route/compare` and `/api/route/tradeoff` with forest-crossing segment overlays and a Pareto Canvas chart (`B2`/`W2`/`R3` live GEE calibration and screenshots pending `EE_PROJECT`). |
| **Field-Validated Accuracy Assessment & Deep Learning** (Phase 8 `M2`, `D4`) | Blocked on ground truth / deferred | Validating the `>= 80%` classification accuracy target (`scripts/accuracy_assessment.py`, `POST /api/accuracy`, [`accuracy.md`](accuracy.md)) using real GPS field reference samples, and upgrading Sentinel-2 NDVI thresholding to Random Forest or Attention U-Net (`decisions.md` D4). |
| **Official Project & National Boundary Sources** (`M4`, `D1`/`D10`) | Pending sign-off | Replacing symmetric `buffer_fallback` corridors (`500 m` / `1000 m` / `2000 m`) with authoritative `approved_boundary` clearance polygons ([`boundary_source.md`](boundary_source.md)) and confirming an official India boundary source for disputed regions. |

---

## References

All academic models, mitigation guidelines, GEE dataset IDs, and statutory references cited in this document are catalogued in [`references.md`](references.md).

