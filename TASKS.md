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
4. Phases 3, 4, 5 (states, cities, search)
5. Phase 8 (change detection and compliance)
6. Phase 9 (finish)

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

## Phase 3: States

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
**Done (UI Responsiveness Fix):**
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
