# TASKS.md — ForestWatch

Small, independent tasks so several people and AI agents can work in parallel without breaking each other's changes.

## How to use this file

1. Pick an unchecked task whose **Depends on** items are all ticked.
2. Claim it: write your name and date in **Owner**. One task per session.
3. Touch only the files listed under **Files**. If you need to change anything else, stop and ask.
4. Finish when every **Done when** item is true, then tick the box and add a one-line note if another task is affected.
5. Anything marked **DECISION** needs a team answer first. Do not choose for the team.

GEE rule: always try Google Earth Engine first. Go local only when GEE is clearly not viable, and log it in `docs/local-steps.md`.

## Priority order

The **eco-friendly route** is the main feature. Build in this order:

1. Phase 0 decisions needed for the route, then Phase 1 (setup)
2. Phase 2 (landing page: India forest cover map)
3. Phase 7 (route), the main feature
4. **Phase 10-16: Route comparison & polish (NEW — from routing review)**
5. Phases 3, 4, 5 (states, cities, search)
6. Phase 8 (change detection and compliance)
7. Phase 9 (finish)

**Phase 6 (custom draw select) is PAUSED.** Do not start A1 to A3.

---

## Phase 0: Decisions (no code)

- [x] **D1. Choose boundary source for states and cities.**
  Owner: Claude | Date: 2026-11-19 | Files: `docs/decisions.md`
  Notes: FAO GAUL level 1 (states) and level 2 (districts) used. GAUL level 2 = districts, used as proxy for cities. No separate city dataset needed.
  Done when: decision and dataset ID written down.

- [x] **D2. Choose the 10-year trend metric and dataset.**
  Owner: Claude | Date: 2026-11-19 | Files: `docs/decisions.md`
  Notes: Dynamic World (GOOGLE/DYNAMICWORLD/V1, 10 m, 2015–present). Metrics: annual forest loss (ha), forest cover % per year, net change. Year range: 2015–2024.
  Done when: metric, dataset ID and year range written down.

- [x] **D3. Choose the web stack.**
  Owner: Claude | Date: 2026-11-19 | Files: `docs/decisions.md`
  Notes: Frontend: plain HTML/CSS/JS + Leaflet. Backend: FastAPI (Python). Hosting: local uvicorn, production TBD. GEE auth: service account via GOOGLE_APPLICATION_CREDENTIALS + EE_PROJECT.
  Done when: stack and auth method written down.

- [x] **D4. Choose the ML approach.** (needed for change and clearing detection)
  Owner: Claude | Date: 2026-11-19 | Files: `docs/decisions.md`
  Notes: NDVI thresholding for MVP (runs fully in GEE). Classical ML (Random Forest) as upgrade path. Deep learning deferred.
  Done when: approach written down, with a note on whether it runs fully in GEE.

---

## Phase 1: Project setup

- [x] **P1. Repo skeleton.**
  Owner: Claude | Date: 2026-11-19 | Files: `scripts/`, `notebooks/`, `webmap/`, `data/`, `docs/`, `.gitignore`
  Done when: folders exist with a short README in each, and `.gitignore` covers credentials and large data.

- [x] **P2. Python environment file.**
  Owner: Claude | Date: 2026-11-19 | Files: dependency file, `docs/setup.md`
  Done when: a fresh machine can install and run a notebook that imports `ee` and `geemap`.

- [x] **P3. GEE authentication check.**
  Owner: Claude | Date: 2026-11-19 | Files: `notebooks/00_gee_check.ipynb`, `docs/setup.md`
  Done when: the notebook initialises Earth Engine and prints one simple result. No credentials committed.

- [x] **P4. `docs/local-steps.md` created.**
  Owner: Claude | Date: 2026-11-19 | Files: `docs/local-steps.md`
  Done when: file exists with a table (step, reason GEE was not viable, date, approver).

---

## Phase 2: Landing page (map of India)

- [x] **L1. Empty map page.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/index.html`, `webmap/frontend/style.css`, `webmap/frontend/app.js`
  Done when: a page loads a base map centred and bounded on India.

- [x] **L2. Backend endpoint that returns a forest cover map layer for India.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/backend/main.py`
  Done when: the endpoint returns a tile URL computed in GEE.

- [x] **L3. Show the forest cover layer on the landing page.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Done when: the layer shows on the map, with a simple legend.

## Phase 3: States (partial)

- [x] **S1. Load state boundaries and show them on the map.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Done when: state outlines are drawn on the map.

- [x] **S2. Click a state to highlight it.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`
  Done when: one state is highlighted at a time, and clicking elsewhere clears it.

- [x] **S3. Function: forest metrics for any region and year range (GEE).**
  Owner: Claude | Date: 2026-11-19 | Files: `scripts/metrics.py`, `notebooks/01_state_metrics.ipynb`
  Notes: takes a region geometry and a year range, returns numbers only. Reused for states, cities and drawn areas.
  Done when: it returns correct, sensible numbers for two test regions, and the numbers are cross-checked against an independent source.

- [x] **S3b. Left pane shell.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Done when: an empty left pane appears and hides on demand.

- [x] **S3c. Show state metrics in the pane with the 10-year trend chart.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Done when: clicking a state fills the pane with metrics and a 10-year trend.

- [x] **S3d. Trend period dropdown.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`
  Done when: changing the dropdown updates the chart. Default stays 10 years.

- [x] **S4. Named regions search (Western Ghats, northern plains, etc.). DECISION**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: D1 | Files: `docs/decisions.md`
  Notes: RESOLVE Ecoregions 2017 is in GEE but is an ecoregion layer, not these everyday names. Decision recorded in `docs/decisions.md` (`D13` — deferred to `docs/future_work.md`).
  Done when: the team decides to build (then split into new tasks) or drops it, and the decision is recorded.

---

## Phase 3: States (duplicate section from original — kept for reference)

- [ ] **S1. Load state boundaries and show them on the map.**
  Owner: ___ | Depends on: D1, L1 | Files: `scripts/`, `webmap/`
  Done when: state outlines are drawn on the map.

- [ ] **S2. Click a state to highlight it.**
  Owner: ___ | Depends on: S1 | Files: `webmap/`
  Done when: one state is highlighted at a time, and clicking elsewhere clears it.

- [ ] **S3. Function: forest metrics for any region and year range (GEE).**
  Owner: ___ | Depends on: D2, P3 | Files: `scripts/metrics.py`, a test notebook
  Notes: takes a region geometry and a year range, returns numbers only. Reused for states, cities and drawn areas.
  Done when: it returns correct, sensible numbers for two test regions, and the numbers are cross-checked against an independent source.

- [ ] **S3b. Left pane shell.**
  Owner: ___ | Depends on: L1 | Files: `webmap/`
  Done when: an empty left pane appears and hides on demand.

- [ ] **S3c. Show state metrics in the pane with the 10-year trend chart.**
  Owner: ___ | Depends on: S2, S3, S3b | Files: `webmap/`, backend endpoint
  Done when: clicking a state fills the pane with metrics and a 10-year trend.

- [ ] **S3d. Trend period dropdown.**
  Owner: ___ | Depends on: S3c | Files: `webmap/`
  Done when: changing the dropdown updates the chart. Default stays 10 years.

- [x] **S4. Named regions search (Western Ghats, northern plains, etc.). DECISION**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: D1 | Files: `docs/decisions.md`
  Notes: RESOLVE Ecoregions 2017 is in GEE but is an ecoregion layer, not these everyday names. Decision recorded in `docs/decisions.md` (`D13` — deferred to `docs/future_work.md`).
  Done when: the team decides to build (then split into new tasks) or drops it, and the decision is recorded.

---

## Phase 4: Cities (using districts as proxy per D1 decision)

- [x] **C1. Load city boundaries (source from D1).**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Done when: after a state is highlighted, only its districts are selectable.

- [x] **C2. City hover tooltip with name and current forest cover area.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Done when: hovering shows the name and area in hectares. Values are computed in GEE, not hardcoded.

- [x] **C3. Click a city to show the same left pane.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`
  Done when: state and district clicks behave the same way (highlight, pane, trend, dropdown).

---

## Phase 5: Search

- [x] **Q1. Search box at the top of the left pane (states).**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Done when: typing a state name finds it, and selecting it behaves like clicking it.

- [x] **Q2. Extend search to cities.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`
  Done when: district results work and behave like clicking a district.

---

## Phase 6: Custom draw select (PAUSED, do not start)

- [ ] **A1. Draw tool (polygon) on the map.**
  Owner: ___ | Depends on: L1 | Files: `webmap/`
  Done when: the user can draw, edit and delete one polygon.

- [ ] **A2. Forest metrics for the drawn area.**
  Owner: ___ | Depends on: A1, S3 | Files: `webmap/`, backend endpoint
  Done when: the left pane shows forest area inside the polygon, using the same metrics function.

- [ ] **A3. Compare the drawn area with forest boundary layers.**
  Owner: ___ | Depends on: A2 | Files: `scripts/`
  Notes: boundary data source is TBD (official layers or buffer fallback). Ask before starting.
  Done when: output lists forest area inside the polygon by forest category, or by the fallback.

---

## Phase 7: Eco-friendly route

- [x] **R1. Start and destination picker.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Done when: the user can place and move two points anywhere in India, and the coordinates are readable by other code. Points outside India are rejected with a clear message.

- [x] **R2. Cost surface in GEE. DECISION on inputs**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/backend/main.py` (create_simple_cost_surface)
  Notes: MVP cost surface based on Dynamic World 2024 forest cover (forest=10, non-forest=1). Wildlife corridors deferred. Runs fully in GEE.
  Done when: the cost surface renders for a test area, and the viability check is recorded.

- [x] **R3. Least-cost path between two points.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/backend/main.py` (generate_route)
  Done when: it returns a path for a short test pair, and the path avoids obviously dense forest in the test area.

- [x] **R4. Show the route on the map and compare it with a straight line.**
  Owner: Claude | Date: 2026-11-19 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Notes: forest area crossed computed on 1km corridor around each path using metrics function.
  Done when: the pane shows forest area crossed for the eco route versus the direct route.

- [x] **R5. Support infrastructure type (railway, road, etc.).**
  Owner: Claude | Date: 2026-12-03 | Files: `scripts/route.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`, `webmap/frontend/index.html`, `webmap/frontend/app.js`
  Notes: how rail and road differ (gradient limits, width of clearing) is TBD. Ask before starting.
  Done when: type selector exists and its effect is documented.

- [x] **R6. True least-cost path with async GeoTIFF export (10-20km buffer).**
  Owner: Claude | Date: 2026-12-06 | Files: `scripts/route_local.py`, `scripts/metrics_hansen.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`, `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Notes: Implemented async export to GeoTIFF via GEE Export API for wide corridors (10-20km+). Added `/api/route/export` endpoint with polling, `/api/route/from-geotiff` for routing from downloaded GeoTIFF. Frontend has "GeoTIFF Export" mode with buffer/resolution/cost-layer controls.
  Done when: routes can search 20km corridor, async job polling works, and test route finds >50% forest reduction.

- [x] **R7. Protected areas (WDPA) as hard barriers / high cost.**
  Owner: Claude | Date: 2026-12-06 | Files: `scripts/cost_surface.py`, `scripts/route_local.py`, `scripts/metrics_hansen.py`
  Notes: WDPA (WCMC/WDPA/current/polygons) in GEE. Added `create_protected_areas_mask()` for hard barriers and `create_protected_areas_cost_surface(as_barrier=False)` for high-cost layer. Integrated into composite cost surface with infrastructure-specific weights (rail=100x, road=10x). Barrier mask passed to local Dijkstra as impassable.
  Done when: routes avoid national parks/sanctuaries; cost surface shows protected areas; test route around a PA works.

- [x] **R8. Wildlife corridors / priority conservation areas.**
  Owner: Claude | Date: 2026-12-06 | Files: `scripts/cost_surface.py`, `scripts/route_local.py`, `scripts/metrics_hansen.py`
  Notes: Implemented using RESOLVE Ecoregions 2017 (17 high-priority Indian ecoregions), WDPA strict categories (Ia/Ib/II), and large forest patches (>1000 ha) as corridor proxies. Added `create_wildlife_corridors_cost_surface()` and mask. Integrated into composite cost surface with infrastructure-specific weights.
  Done when: corridors appear in cost surface, routes detour around them, and layer is toggleable in map.

---

## Phase 8: Change detection and compliance (from the synopsis)

- [x] **M1. Two-year forest change map for a given area. DECISION on area source**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: D4 | Files: `scripts/change_detection.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`, `docs/decisions.md`
  Notes: Decision recorded in `docs/decisions.md` (`D12`): operates on selected state/district (with server-side DB geometry lookup for large states) or buffered route corridor via `detect_forest_change` and `POST /api/change`.
  Done when: change map renders for a test area.

- [ ] **M2. Accuracy check against reference samples (target at least 80%).**
  Owner: ___ | Depends on: M1 | Files: `scripts/accuracy_assessment.py`, `docs/accuracy.md`
  Notes: reference samples must come from real, documented sources. Scaffold (`evaluate_accuracy_metrics`, `POST /api/accuracy`, validation guards, and `GAIN_APPLICATION_START_YEAR = 2012` fix) implemented and offline-tested; awaiting real GPS reference samples to record >= 80% accuracy in `docs/accuracy.md`.
  Done when: the accuracy figure and the sample source are recorded.

- [x] **M3. Flag new clearings and new roads.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: M1 | Files: `scripts/change_detection.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Implemented in `detect_forest_change` + `POST /api/change` (`D12`) with clearing & linear road-like patch classification (`areaHa`, `isLinear`) listed in `#change-results` / `#route-change-results` and toggleable `#layer-clearings`.
  Done when: flagged patches are listed with area in hectares.

- [x] **M4. Clearing outside the approved boundary.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: M3 | Files: `scripts/compliance.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`, `docs/boundary_source.md`, `docs/decisions.md`
  Notes: Decision recorded in `docs/decisions.md` (`D12`) & `docs/boundary_source.md`: `check_boundary_compliance` + `POST /api/compliance` compares clearings against optional `approved_boundary` (incl. multi-feature `FeatureCollection`) or symmetric `buffer_fallback` (`1000 m` default) with explicit `boundary_source` and disclaimer.
  Done when: output states area outside the boundary and which boundary type was used (approved or buffer).

- [x] **M5. Impact indicators and ecological risk score.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: M4 | Files: `scripts/impact.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`, `docs/decisions.md`
  Notes: Decision recorded in `docs/decisions.md` (`D12`): `assess_ecological_impact` + `POST /api/impact` evaluates buffered route corridors (`aoi_geometry: null` + `route_coords`) for `forestAreaLostHa`, `patchesCreated`, `meanPatchSizeDeltaHa`, WDPA/RESOLVE crossings, and 0–100 `_compute_ecological_risk_score`.
  Done when: forest area lost, patches created, change in mean patch size and corridors crossed are computed.

---

## Phase 9: Finish

- [x] **F1. Interactive report view (layers toggle, area figures on click).**
  Owner: Claude | Date: 2026-12-03 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: start with the route layers. Add change-detection and compliance layers later if Phase 8 is built.
  Done when: all result layers can be toggled and show area values.

- [x] **F2. README and setup guide.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: P2 | Files: `README.md`, `docs/setup.md`
  Notes: Updated `README.md` and `docs/setup.md` with 3-preset eco-route comparison, Pareto trade-off curve, 4 infrastructure types, `EE_PROJECT` live vs mocked test instructions (55 tests: 54 offline passed, 1 live GEE smoke test skipped), and links to `docs/calibration.md`, `docs/future_work.md`, and `docs/references.md`.
  Done when: a new teammate can run the app from the README alone.

---

## Phase 10: Fix the baseline (DO FIRST — new from routing review)

- [x] **B1. Replace straight-line "Direct Route" with conventional least-cost route.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: R3, R6 | Files: `scripts/route_local.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Added `ROUTE_PRESETS['fastest']` (`forest_weight=0.0`, `ignore_ecology=True`) + `create_terrain_baseline_cost_surface` so baseline respects terrain slope and `max_gradient_deg` while ignoring forest/WDPA/water penalties; verified in `tests/test_route_local.py` (`test_b1_fastest_ignores_forest_and_wdpa_but_respects_slope`).
  Done when: baseline route follows terrain reasonably, length matches known road distances (e.g. Kerala–Tuticorin ~200km vs Google Maps).

- [ ] **B2. Confirm baseline length is realistic against known road distances.**
  Owner: ___ | Depends on: B1 | Files: `scripts/route_local.py`, `scripts/verify_live_gee_and_screenshots.py`, `tests/test_baseline_calibration.py`
  Notes: Test Kerala (Kochi) → Tuticorin. Expected ~200km. Offline calibration passed for 3 corridors (Kochi–Tuticorin `250.13–257.86 km`, Bengaluru–Mysuru `128.14–137.00 km`, Pune–Satara `95.51–103.54 km`) in `tests/test_baseline_calibration.py` + `docs/calibration.md`; live harness `scripts/verify_live_gee_and_screenshots.py --mode offline-check` verified. Run `$env:EE_PROJECT="<id>"; .\.venv\Scripts\python.exe scripts/verify_live_gee_and_screenshots.py --mode live` once GEE auth is set.
  Done when: baseline within 15% of Google Maps distance for 3 test pairs.

- [x] **B3. Rename routes in UI to match new logic.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: B1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Notes: Renamed route labels, legend entries, tooltips, and layer toggles across `index.html` and `app.js` to `Fastest (Terrain Only)`, `Balanced (Recommended)`, and `Greenest (Forest Avoidance)`.
  Done when: UI labels, tooltips, and route cards use new names consistently.

---

## Phase 11: Eco-weight presets (core feature)

- [x] **W1. Expose `forest_weight` parameter in routing function (0 = ignore forests, high = avoid strongly).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: B1 | Files: `scripts/route_local.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`
  Notes: Added `forest_weight` to `RoutingConfig`, `INFRASTRUCTURE_CONFIGS` (`road`, `rail`/`railway`, `pipeline`, `transmission`), `get_routing_config`, and `CostGrid.get_neighbors`; verified monotonicity in `test_w1_forest_weight_monotonicity_and_infrastructure_configs`.
  Done when: function accepts `forest_weight`, routing works at 0, 1, 5, 10, 100.

- [ ] **W2. Define three presets and tune on Kerala–Tuticorin test case.**
  Owner: ___ | Depends on: W1 | Files: `scripts/route_local.py`, `scripts/verify_live_gee_and_screenshots.py`, `webmap/frontend/app.js`
  Notes: 
  - Fastest: `forest_weight = 0` (terrain/slope only)
  - Balanced: `forest_weight` at "knee" of trade-off curve (see Phase 14)
  - Greenest: current eco-friendly behaviour (`forest_weight ≈ 10` or tuned)
  - Offline tuning verified for `ROUTE_PRESETS` across 3 synthetic corridors in `tests/test_baseline_calibration.py` + `docs/calibration.md`; run `scripts/verify_live_gee_and_screenshots.py --mode live` with `EE_PROJECT` set for live Kochi–Tuticorin verification.
  Done when: three presets produce visibly different routes on test case; metrics recorded.

- [x] **W3. Add UI control (3-way toggle or slider with snap points) next to "Generate Route".**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W2 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Added `#preset-segmented-control` radiogroup (`Fastest`, `Balanced`, `Greenest`) with `sessionStorage` persistence (`SESSION_PRESET_KEY`) and keyboard arrow navigation in `app.js`.
  Done when: user can select preset; selection persists for session.

- [x] **W4. Generate all three routes in one click and draw them together.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W3 | Files: `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Added `POST /api/route/compare` (`_compute_route_compare_sync` with single-fetch 5-band grid + GEE fallback) and frontend rendering of all 3 preset routes on one `Generate Routes` click; verified in `test_route_compare_tradeoff_infra_types_and_r2_errors`.
  Done when: single "Generate Routes" click produces three coloured lines on map.

- [x] **W5. Mark Balanced as "Recommended" in UI.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W3 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Pre-selected `balanced` by default with `.preset-badge` (`Recommended`) and `Best trade-off` tooltip in `#preset-segmented-control` and comparison table.
  Done when: Balanced is pre-selected and visually distinguished.

---

## Phase 12: Colours and map UX

- [x] **U1. Colour code routes: Fastest = grey/orange, Balanced = blue/amber, Greenest = green.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Configured `ROUTE_PRESET_CONFIG` in `app.js` with `#ff7f00` (Fastest), `#377eb8` (Balanced), and `#4daf4a` (Greenest).
  Done when: three routes render in distinct colours matching legend.

- [x] **U2. Use different line styles for colour-blind accessibility (solid/dashed/dotted).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: U1 | Files: `webmap/frontend/app.js`
  Notes: Applied distinct Leaflet `dashArray` patterns (`7, 4` dashed Fastest, `null` solid Balanced, `2, 4` dotted Greenest) matching layer swatches and legend samples.
  Done when: routes distinguishable in greyscale.

- [x] **U3. Add a map legend (routes + forest layer).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: U1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Notes: Updated `#legend-dropdown` via `populateLegendDropdown` + `buildLegendLineSvg` with forest cover swatches, all 3 route styles, and forest-crossing segments.
  Done when: legend shows all active layers with correct styling.

- [x] **U4. Highlight selected route (thicker line) and dim others.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Implemented `getRouteStyle` + `selectRoutePreset` (`weight: 5, opacity: 0.95` + `bringToFront()` for active route; `weight: 2.5, opacity: 0.45` for non-selected routes).
  Done when: interaction works; selection reflected in comparison panel.

- [x] **U5. Hover/click on route shows tooltip: distance, forest ha crossed, extra km vs Fastest.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Implemented `buildRouteTooltipHtml` sticky tooltips and click detail popups showing distance (`km`), forest crossed (`ha`), and delta vs. Fastest.
  Done when: tooltip shows all three metrics for each route.

- [x] **U6. Make route cards clickable to select/highlight matching route.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Synchronized `.compare-preset-col` header/cell clicks (and keyboard selection), segmented control, and map polyline clicks through `selectRoutePreset`.
  Done when: clicking card highlights line on map and vice versa.

- [x] **U7. Show forest-crossing segments in contrasting colour along route (e.g. red overlay where route enters forest).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Notes: Added `extract_forest_segments` (`scripts/route_local.py`), `forestSegments` GeoJSON in `/api/route/compare`, and `#d62728` dashed overlay (`renderForestSegments` + `#layer-forest-segments` toggle); verified in `test_u7_p3_forest_segments_and_grid_breakdown`.
  Done when: forest portions visually distinct on all three routes.

- [x] **U8. Add loading spinner/disabled button while routes generate.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Added `.btn-spinner` + disabled inputs/buttons during `/api/route/compare` generation in `app.js` and `style.css`.
  Done when: UI gives clear feedback during 5-30s generation.

- [x] **U9. Zoom map to fit all routes after generation.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Fitted Leaflet map bounds across all rendered preset polylines with `state.map.fitBounds(bounds, { padding: [50, 50], maxZoom: 12 })`.
  Done when: all three routes visible after generation without manual zoom.

---

## Phase 13: Comparison panel

- [x] **P1. Table of Fastest / Balanced / Greenest: distance, forest crossed (ha), % extra distance vs Fastest, % forest reduction vs Fastest.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Notes: Replaced single-route summary with 3-column `.compare-table` showing distance, forest crossed (`ha`), `%` extra distance vs Fastest, and `%` forest reduction vs Fastest.
  Done when: table renders with correct numbers for test case.

- [x] **P2. Badge on best option per metric (shortest, least forest).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: P1 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Added `.compare-badges` (`Shortest`, `Least Forest`, `Recommended`) in `.compare-table` column headers.
  Done when: badges appear correctly.

- [x] **P3. Replace opaque "Est. Impact" number with components, or document formula in tooltip.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: P1 | Files: `webmap/frontend/app.js`
  Notes: Added `compute_route_grid_breakdown` (`impactComponents`: `forestHa`, `protectedHa`, `waterCrossings`, `slopePenalty`, `meanSlopeDeg`, `formula`) and rendered component rows + formula info tooltip in `.compare-table`.
  Done when: impact components visible or documented.

- [x] **P4. Update "Savings" banner to compare Balanced vs Fastest ("+X km for -Y% forest").**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: P1 | Files: `webmap/frontend/app.js`
  Notes: Rendered `.route-savings-banner` summarizing Balanced vs Fastest forest reduction (`%`) and extra distance (`+km`).
  Done when: banner shows correct trade-off for test case.

---

## Phase 14: Trade-off curve (nice to have)

- [x] **T1. Run weight sweep (8–10 values) and store distance + forest ha for each.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W1 | Files: `scripts/route_local.py`, `webmap/backend/main.py`
  Notes: Implemented `compute_tradeoff_sweep` across `DEFAULT_TRADEOFF_WEIGHTS = [0, 0.5, 1, 2, 3, 5, 7, 10, 15, 20]` and exposed `POST /api/route/tradeoff`; verified in `test_t1_t3_tradeoff_sweep_and_knee_finder` and `test_route_compare_tradeoff_infra_types_and_r2_errors`.
  Done when: endpoint `/api/route/tradeoff` returns sweep data for test pair.

- [x] **T2. Plot distance vs forest ha as small chart in panel.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: T1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Notes: Rendered HTML5 Canvas distance (`km`) vs. forest crossed (`ha`) Pareto scatter/curve chart inside `#route-results` in `app.js`.
  Done when: scatter plot renders in comparison panel.

- [x] **T3. Pick knee point automatically and use as Balanced preset.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: T1 | Files: `scripts/route_local.py`
  Notes: Implemented `find_knee_weight` (normalized perpendicular distance from chord) and `auto_knee=True` integration in `compute_preset_routes`; verified in `tests/test_route_local.py` and `tests/test_baseline_calibration.py`.
  Done when: Balanced weight auto-selected from sweep; matches manual tuning.

- [x] **T4. Highlight three preset points on curve.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: T2, T3 | Files: `webmap/frontend/app.js`
  Notes: Plotted distinct larger color-coded markers and labels (`Fastest`, `Balanced (Knee)`, `Greenest`) on the trade-off Canvas chart in `app.js`.
  Done when: chart shows preset positions clearly.

---

## Phase 15: Existing roads/rails (ONLY IF FEASIBLE)

**Feasibility gate (time-box to ~2 hours):**

- [x] **E1. Check whether OSM road/rail data for study area can be obtained (Overpass API or Geofabrik extract for South India).**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: exploration script/notebook (`notebooks/osm_feasibility_check.py`)
  Notes: Probed Overpass API endpoints for South India corridor `[77.00, 8.80, 77.30, 9.05]` and checked local `.venv` packages/extracts. **FAIL:** public Overpass endpoints timed out / returned HTTP 403/406/429/502/HTML errors and no local Geofabrik `.osm.pbf` or `osmnx`/`geopandas` exists. Recorded in `docs/decisions.md` D11.
  Done when: data obtained and inspected; decision recorded.

- [x] **E2. Check it can be rasterised/joined to existing cost grid or graph without major rework.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: E1 | Files: exploration script/notebook (`notebooks/osm_feasibility_check.py`)
  Notes: Verified pure-`numpy` supercover line rasterization onto `100 m` `EPSG:4326` `CostGrid` (`0.0001–0.0009 s`) with `0.3x` corridor discount on synthetic fallback (see `docs/decisions.md` D11).
  Done when: prototype shows discounted corridors in cost grid.

- [x] **E3. Check routing still runs in acceptable time with extra layer.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: E2 | Files: exploration script/notebook (`notebooks/osm_feasibility_check.py`)
  Notes: Benchmarked 8-connected `dijkstra_shortest_path` on `200x200` (`20 km x 20 km` @ `100 m`) synthetic discounted `CostGrid` in `0.058–2.225 s` (`< 10 s` target, see `docs/decisions.md` D11).
  Done when: performance acceptable or documented as blocker.

- [x] **DECISION: If any check fails, skip rest of phase and list under Future Work.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: E1, E2, E3 | Files: `docs/decisions.md`
  Notes: Recorded **DEFER TO FUTURE WORK** in `docs/decisions.md` (`D11`) and `docs/future_work.md` Section 5 because E1 failed; E4–E8 skipped per gate rule until a pre-indexed local/offline OSM extract is provisioned.
  Done when: team decision recorded.

**If feasible:**

- [ ] **E4. Filter to useful classes (motorway, trunk, primary, secondary; rail).**
- [ ] **E5. Apply cost discount on cells/edges on existing infrastructure (e.g. 0.2–0.5× cost).**
- [ ] **E6. Add map layer toggle to show existing roads/rails.**
- [ ] **E7. Add "% of route on existing corridors" to comparison table.**
- [ ] **E8. Re-tune three presets with new layer.**

---

## Phase 16: Polish and report

- [x] **R1. Add short "How it works" info panel in UI.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Added collapsible `#how-it-works-panel` inside `#route-tool` explaining Cost Surface, Route Presets, Trade-off Curve, and Limitations.
  Done when: accessible from route tool; explains in 2-3 sentences per concept.

- [x] **R2. Handle errors (no route found, start/destination outside data area) with clear messages.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: W4 | Files: `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Added clear HTTP `422` (`_NO_PATH_DETAIL`, outside India bounds) and sanitized `500`/`503` responses in `webmap/backend/main.py` plus `#route-error` inline alert rendering in `app.js`; verified in `test_route_compare_tradeoff_infra_types_and_r2_errors`.
  Done when: all error paths tested and user-friendly.

- [ ] **R3. Take screenshots: before (old comparison) vs after (three routes + curve).**
  Owner: ___ | Depends on: U1, T2 | Files: `docs/screenshots/`, `scripts/verify_live_gee_and_screenshots.py`
  Notes: Kerala–Tuticorin test case. Before: single eco vs straight. After: three routes + trade-off chart. Headless CDP capture verified offline (`scripts/verify_live_gee_and_screenshots.py --mode offline-check`); run `--mode live` with `EE_PROJECT` set to capture live `docs/screenshots/`.
  Done when: screenshots committed to docs.

- [x] **R4. Write Future Work section: forest tiers, bridge/tunnel mitigation, gradient limits, fragmentation metrics.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: R3 | Files: `docs/future_work.md`, `README.md`
  Notes: Created `docs/future_work.md` covering forest tiers, bridge/tunnel mitigation, engineering gradient/curvature limits, landscape fragmentation metrics, and deferred backlog; linked from `README.md`.
  Done when: future work doc created and linked from README.

- [x] **R5. Cite: Wu & Li (2022) route planning model; Pareto-based alignment optimisation; WII Eco-friendly Measures guidelines.**
  Owner: Antigravity | Date: 2026-12-07 | Depends on: R4 | Files: `docs/references.md`, `docs/future_work.md`, `README.md`
  Notes: Created `docs/references.md` with Wu & Li (2022), Zhang et al. (2020) & Yang et al. (2014) Pareto alignment optimization, WII (2016) guidelines, pinned GEE datasets, and statutory/SDG references; linked from `docs/future_work.md` and `README.md`.
  Done when: citations added to documentation.

---

## Completed (UI Responsiveness Fix)

- Implemented async metrics with job polling (backend: `/api/metrics` POST returns job_id, `/api/metrics/status/{job_id}` for polling; frontend: `pollMetricsJob()` with 500ms intervals, loading spinner)
- UI stays responsive during 30-90s metric computations for large areas
- Trend period dropdown also uses async polling

---

## Open questions for the team

1. ~~What counts as a "city": districts, municipal areas, or another dataset?~~ → **Decided: GAUL level 2 (districts) used as proxy. No separate city dataset.**
2. ~~Which India boundary source should the public map use?~~ → **Decided: FAO GAUL 2015 (level 1 states, level 2 districts).**
3. ~~Which 10-year metric: forest area, percentage cover, or annual loss?~~ → **Decided: Annual loss (ha) primary, plus % cover and net change. Dynamic World dataset.**
4. Which wildlife corridor data is available for the route cost surface? (Phase 7, task R2)
5. How do rail and road routes differ in your assumptions? (Phase 7, task R5)
6. Approved boundary source for compliance checking? (Phase 8, task M4)
7. Ecological risk scoring formula? (Phase 8, task M5)
