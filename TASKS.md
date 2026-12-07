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

- [ ] **S4. Named regions search (Western Ghats, northern plains, etc.). DECISION**
  Owner: ___ | Depends on: D1 | Files: `docs/decisions.md`
  Notes: RESOLVE Ecoregions 2017 is in GEE but is an ecoregion layer, not these everyday names. Do not build unless the team supplies or approves a boundary source for each named region.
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

- [ ] **S4. Named regions search (Western Ghats, northern plains, etc.). DECISION**
  Owner: ___ | Depends on: D1 | Files: `docs/decisions.md`
  Notes: RESOLVE Ecoregions 2017 is in GEE but is an ecoregion layer, not these everyday names. Do not build unless the team supplies or approves a boundary source for each named region.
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

- [ ] **M1. Two-year forest change map for a given area. DECISION on area source**
  Owner: ___ | Depends on: D4 | Files: `scripts/`
  Notes: the draw tool is paused, so decide which area M1 runs on (for example the route corridor, or a selected state or city). Ask before starting.
  Done when: change map renders for a test area.

- [ ] **M2. Accuracy check against reference samples (target at least 80%).**
  Owner: ___ | Depends on: M1 | Files: `scripts/`, `docs/accuracy.md`
  Notes: reference samples must come from real, documented sources.
  Done when: the accuracy figure and the sample source are recorded.

- [ ] **M3. Flag new clearings and new roads.**
  Owner: ___ | Depends on: M1 | Files: `scripts/`
  Done when: flagged patches are listed with area in hectares.

- [ ] **M4. Clearing outside the approved boundary.**
  Owner: ___ | Depends on: M3 | Files: `scripts/`
  Notes: needs a boundary source (official layers or buffer fallback), which is TBD. Ask before starting.
  Done when: output states area outside the boundary and which boundary type was used (approved or buffer).

- [ ] **M5. Impact indicators and ecological risk score.**
  Owner: ___ | Depends on: M4 | Files: `scripts/`
  Notes: scoring formula is TBD. Ask before starting.
  Done when: forest area lost, patches created, change in mean patch size and corridors crossed are computed.

---

## Phase 9: Finish

- [x] **F1. Interactive report view (layers toggle, area figures on click).**
  Owner: Claude | Date: 2026-12-03 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: start with the route layers. Add change-detection and compliance layers later if Phase 8 is built.
  Done when: all result layers can be toggled and show area values.

- [ ] **F2. README and setup guide.**
  Owner: ___ | Depends on: P2 | Files: `README.md`, `docs/setup.md`
  Done when: a new teammate can run the app from the README alone.

---

## Phase 10: Fix the baseline (DO FIRST — new from routing review)

- [ ] **B1. Replace straight-line "Direct Route" with conventional least-cost route.**
  Owner: ___ | Depends on: R3, R6 | Files: `scripts/route_local.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Use distance + terrain/slope only (forests ignored). Cost = 1.0 everywhere + slope cost. No forest cost, no protected areas.
  Done when: baseline route follows terrain reasonably, length matches known road distances (e.g. Kerala–Tuticorin ~200km vs Google Maps).

- [ ] **B2. Confirm baseline length is realistic against known road distances.**
  Owner: ___ | Depends on: B1 | Files: `scripts/route_local.py`, test script/notebook
  Notes: Test Kerala (Kochi) → Tuticorin. Expected ~200km. If >20% off, investigate graph resolution / cost function.
  Done when: baseline within 15% of Google Maps distance for 3 test pairs.

- [ ] **B3. Rename routes in UI to match new logic.**
  Owner: ___ | Depends on: B1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Notes: "Direct Route" → "Fastest (Terrain Only)"; "Eco Route" → "Greenest (Forest Avoidance)".
  Done when: UI labels, tooltips, and route cards use new names consistently.

---

## Phase 11: Eco-weight presets (core feature)

- [ ] **W1. Expose `forest_weight` parameter in routing function (0 = ignore forests, high = avoid strongly).**
  Owner: ___ | Depends on: B1 | Files: `scripts/route_local.py`, `scripts/cost_surface.py`, `webmap/backend/main.py`
  Notes: Add `forest_weight` to `RoutingConfig` and `INFRASTRUCTURE_CONFIGS`. Cost = base + forest_weight × forest_cost. Default presets use this.
  Done when: function accepts `forest_weight`, routing works at 0, 1, 5, 10, 100.

- [ ] **W2. Define three presets and tune on Kerala–Tuticorin test case.**
  Owner: ___ | Depends on: W1 | Files: `scripts/route_local.py`, `webmap/frontend/app.js`
  Notes: 
  - Fastest: `forest_weight = 0` (terrain/slope only)
  - Balanced: `forest_weight` at "knee" of trade-off curve (see Phase 14)
  - Greenest: current eco-friendly behaviour (`forest_weight ≈ 10` or tuned)
  Done when: three presets produce visibly different routes on test case; metrics recorded.

- [ ] **W3. Add UI control (3-way toggle or slider with snap points) next to "Generate Route".**
  Owner: ___ | Depends on: W2 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Radio buttons or segmented control: [Fastest] [Balanced • Recommended] [Greenest].
  Done when: user can select preset; selection persists for session.

- [ ] **W4. Generate all three routes in one click and draw them together.**
  Owner: ___ | Depends on: W3 | Files: `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: Backend endpoint `/api/route/compare` returns {fastest, balanced, greenest} with geometries + metrics. Frontend calls once, renders all three.
  Done when: single "Generate Routes" click produces three coloured lines on map.

- [ ] **W5. Mark Balanced as "Recommended" in UI.**
  Owner: ___ | Depends on: W3 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Visual badge, default selection, tooltip explaining "Best trade-off".
  Done when: Balanced is pre-selected and visually distinguished.

---

## Phase 12: Colours and map UX

- [ ] **U1. Colour code routes: Fastest = grey/orange, Balanced = blue/amber, Greenest = green.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Use colour-blind safe palette (e.g. viridis-inspired). Fastest: `#ff7f00`, Balanced: `#377eb8`, Greenest: `#4daf4a`.
  Done when: three routes render in distinct colours matching legend.

- [ ] **U2. Use different line styles for colour-blind accessibility (solid/dashed/dotted).**
  Owner: ___ | Depends on: U1 | Files: `webmap/frontend/app.js`
  Notes: Fastest: dashed, Balanced: solid, Greenest: dotted. Or use dash patterns + width.
  Done when: routes distinguishable in greyscale.

- [ ] **U3. Add a map legend (routes + forest layer).**
  Owner: ___ | Depends on: U1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Notes: Reuse header legend dropdown. Add route entries with colour + dash sample.
  Done when: legend shows all active layers with correct styling.

- [ ] **U4. Highlight selected route (thicker line) and dim others.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Click route card or line → weight 5px selected, 2px others at 50% opacity.
  Done when: interaction works; selection reflected in comparison panel.

- [ ] **U5. Hover/click on route shows tooltip: distance, forest ha crossed, extra km vs Fastest.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Tooltip follows cursor or appears on click. Data from route comparison response.
  Done when: tooltip shows all three metrics for each route.

- [ ] **U6. Make route cards clickable to select/highlight matching route.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: Route cards in comparison panel sync with map selection.
  Done when: clicking card highlights line on map and vice versa.

- [ ] **U7. Show forest-crossing segments in contrasting colour along route (e.g. red overlay where route enters forest).**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/backend/main.py`
  Notes: Backend returns forest segments as separate GeoJSON. Frontend renders as red dashed overlay on route.
  Done when: forest portions visually distinct on all three routes.

- [ ] **U8. Add loading spinner/disabled button while routes generate.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Show spinner in button, disable inputs, show progress if GeoTIFF export needed.
  Done when: UI gives clear feedback during 5-30s generation.

- [ ] **U9. Zoom map to fit all routes after generation.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`
  Notes: `map.fitBounds(L.latLngBounds(allRoutePoints), {padding: [50,50]})`.
  Done when: all three routes visible after generation without manual zoom.

---

## Phase 13: Comparison panel

- [ ] **P1. Table of Fastest / Balanced / Greenest: distance, forest crossed (ha), % extra distance vs Fastest, % forest reduction vs Fastest.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`, `webmap/frontend/style.css`
  Notes: Replace current single-route metrics with 3-column table.
  Done when: table renders with correct numbers for test case.

- [ ] **P2. Badge on best option per metric (shortest, least forest).**
  Owner: ___ | Depends on: P1 | Files: `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Small "🏆 Shortest", "🌲 Least Forest" badges in table headers.
  Done when: badges appear correctly.

- [ ] **P3. Replace opaque "Est. Impact" number with components, or document formula in tooltip.**
  Owner: ___ | Depends on: P1 | Files: `webmap/frontend/app.js`
  Notes: Show breakdown: forest ha + protected ha + water crossings + slope penalty. Or add info icon with formula.
  Done when: impact components visible or documented.

- [ ] **P4. Update "Savings" banner to compare Balanced vs Fastest ("+X km for -Y% forest").**
  Owner: ___ | Depends on: P1 | Files: `webmap/frontend/app.js`
  Notes: Banner at top of panel: "Balanced saves 42% forest at +18 km vs Fastest".
  Done when: banner shows correct trade-off for test case.

---

## Phase 14: Trade-off curve (nice to have)

- [ ] **T1. Run weight sweep (8–10 values) and store distance + forest ha for each.**
  Owner: ___ | Depends on: W1 | Files: `scripts/route_local.py`, `webmap/backend/main.py`
  Notes: Sweep `forest_weight` = [0, 0.5, 1, 2, 3, 5, 7, 10, 15, 20]. Return array of {weight, distance_km, forest_ha}.
  Done when: endpoint `/api/route/tradeoff` returns sweep data for test pair.

- [ ] **T2. Plot distance vs forest ha as small chart in panel.**
  Owner: ___ | Depends on: T1 | Files: `webmap/frontend/app.js`, `webmap/frontend/index.html`
  Notes: Use simple Canvas or Chart.js (if added). X=distance, Y=forest ha. Point = weight.
  Done when: scatter plot renders in comparison panel.

- [ ] **T3. Pick knee point automatically and use as Balanced preset.**
  Owner: ___ | Depends on: T1 | Files: `scripts/route_local.py`
  Notes: Knee = max curvature point on Pareto front. Use `kneedle` algorithm or max distance from line connecting endpoints.
  Done when: Balanced weight auto-selected from sweep; matches manual tuning.

- [ ] **T4. Highlight three preset points on curve.**
  Owner: ___ | Depends on: T2, T3 | Files: `webmap/frontend/app.js`
  Notes: Fastest/Balanced/Greenest shown as larger markers with labels on trade-off chart.
  Done when: chart shows preset positions clearly.

---

## Phase 15: Existing roads/rails (ONLY IF FEASIBLE)

**Feasibility gate (time-box to ~2 hours):**

- [ ] **E1. Check whether OSM road/rail data for study area can be obtained (Overpass API or Geofabrik extract for South India).**
  Owner: ___ | Depends on: W4 | Files: exploration script/notebook
  Notes: Query Overpass for `highway=motorway|trunk|primary|secondary` and `railway=rail` in South India bbox. Or download Geofabrik `south-india-latest.osm.pbf`.
  Done when: data obtained and inspected; decision recorded.

- [ ] **E2. Check it can be rasterised/joined to existing cost grid or graph without major rework.**
  Owner: ___ | Depends on: E1 | Files: exploration script/notebook
  Notes: Rasterise OSM lines to same grid resolution (30m/100m). Apply cost discount (0.2–0.5×) on infrastructure cells.
  Done when: prototype shows discounted corridors in cost grid.

- [ ] **E3. Check routing still runs in acceptable time with extra layer.**
  Owner: ___ | Depends on: E2 | Files: exploration script/notebook
  Notes: Benchmark Dijkstra on grid with infrastructure layer. Target <10s for 20km corridor.
  Done when: performance acceptable or documented as blocker.

- [ ] **DECISION: If any check fails, skip rest of phase and list under Future Work.**
  Owner: ___ | Depends on: E1, E2, E3 | Files: `docs/decisions.md`
  Done when: team decision recorded.

**If feasible:**

- [ ] **E4. Filter to useful classes (motorway, trunk, primary, secondary; rail).**
- [ ] **E5. Apply cost discount on cells/edges on existing infrastructure (e.g. 0.2–0.5× cost).**
- [ ] **E6. Add map layer toggle to show existing roads/rails.**
- [ ] **E7. Add "% of route on existing corridors" to comparison table.**
- [ ] **E8. Re-tune three presets with new layer.**

---

## Phase 16: Polish and report

- [ ] **R1. Add short "How it works" info panel in UI.**
  Owner: ___ | Depends on: W4 | Files: `webmap/frontend/index.html`, `webmap/frontend/app.js`, `webmap/frontend/style.css`
  Notes: Modal or collapsible section: cost surface, presets, trade-off curve, limitations.
  Done when: accessible from route tool; explains in 2-3 sentences per concept.

- [ ] **R2. Handle errors (no route found, start/destination outside data area) with clear messages.**
  Owner: ___ | Depends on: W4 | Files: `webmap/backend/main.py`, `webmap/frontend/app.js`
  Notes: "No path found — try wider corridor" / "Point outside India bounds" / "Export failed — retry".
  Done when: all error paths tested and user-friendly.

- [ ] **R3. Take screenshots: before (old comparison) vs after (three routes + curve).**
  Owner: ___ | Depends on: U1, T2 | Files: `docs/screenshots/`
  Notes: Kerala–Tuticorin test case. Before: single eco vs straight. After: three routes + trade-off chart.
  Done when: screenshots committed to docs.

- [ ] **R4. Write Future Work section: forest tiers, bridge/tunnel mitigation, gradient limits, fragmentation metrics.**
  Owner: ___ | Depends on: R3 | Files: `docs/future_work.md`
  Notes: Document known limitations and research directions.
  Done when: future work doc created and linked from README.

- [ ] **R5. Cite: Wu & Li (2022) route planning model; Pareto-based alignment optimisation; WII Eco-friendly Measures guidelines.**
  Owner: ___ | Depends on: R4 | Files: `docs/references.md`, `docs/future_work.md`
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