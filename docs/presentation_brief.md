# ForestWatch — Panel Presentation Brief & Mock Q&A

**Institution:** BMSIT&M — Environmental Science Project (BCSP508), Batch 39 (2026–27)  
**Repository:** `satelliteDeforestation`  
**Scope:** India only (`6°–38°N`, `68°–98°E`)  
**SDG Alignment:** SDG 15 — Targets `15.1`, `15.2`, `15.5`, `15.9`

---

## 1. Elevator Pitch (30 Seconds)

**ForestWatch** is an interactive web map built on **Google Earth Engine (GEE)**, **Hansen Global Forest Change (30 m)**, and **Sentinel-2 (10 m)** that helps planners evaluate infrastructure alignments (roads, railways) across India. Given any start and destination point, it generates and compares three routing options — **Fastest** (terrain only), **Balanced** (recommended Pareto trade-off), and **Greenest** (maximum forest avoidance) — alongside state/district forest trends, clearing detection, boundary compliance screening, and ecological impact indicators.

---

## 2. What We Built (Feature Overview)

| Area | What It Does | Key Tech / Dataset |
|---|---|---|
| **Interactive Forest Map** | Forest cover & annual forest loss (`2000–2024`) over India with toggleable layers and legend | Hansen GFC v1.13 (`30 m`), FastAPI PNG tile proxy with TTL cache |
| **State & District Explorer** | Click/search Indian states & districts to view forest area (ha), cover %, annual loss, and a 10-year trend chart (with period dropdown) | `FAO/GAUL/2025` level 1 & 2, SQLite WAL cache, async GEE job polling |
| **Multi-Preset Eco-Routing** *(Main Feature)* | Place draggable **Start (S)** and **Destination (D)** pins anywhere in India; generates **Fastest**, **Balanced (Recommended)**, and **Greenest** routes with a trade-off comparison table | Local A*/Dijkstra on composite GEE cost grid (canopy cover, historical loss, WDPA protected areas, JRC water, SRTM slope) |
| **Change Detection** | Two-year clearing and linear road-like patch detection for a selected region or route corridor | Sentinel-2 NDVI (`10 m`) + Hansen GFC (`30 m`) |
| **Boundary Compliance Screening** | Compares detected clearings against an uploaded **approved boundary** or a symmetric **buffer fallback** (`500 m` / `1000 m` / `2000 m`) | Explicit provenance labeling (`approved_boundary` vs `buffer_fallback`) |
| **Ecological Impact & Fragmentation** | Reports forest area lost (ha), patch count / fragmentation indicators, WDPA & RESOLVE ecoregion crossings, and a composite risk score | GEE `connectedComponents`, WDPA, RESOLVE Ecoregions 2017 |
| **Accuracy Assessment Scaffold** | Computes confusion matrix, overall accuracy, and kappa score against reference samples | `POST /api/accuracy` (ready for real GPS ground-truth samples) |

---

## 3. System Architecture (Quick Walkthrough)

```text
Browser (HTML/CSS/JS + Leaflet)
   │  • State/district search, metrics & 10-year trend chart
   │  • Draggable S/D pins, 3-preset route comparison & layer toggles
   ▼
FastAPI Backend (webmap/backend/main.py)
   │  • Server-side PNG tile proxy (tile_server/cache.py — no GEE tokens leaked)
   │  • SQLite WAL cache (data/forestwatch.db) for instant repeat queries
   │  • Bounded async job store for long-running GEE computations
   ▼
Google Earth Engine (Cloud) + Local A* Solver (scripts/route_local.py)
   • GEE first: Hansen GFC, Sentinel-2, SRTM DEM, WDPA, JRC Water, RESOLVE
   • Local only where GEE is not viable: bounded A*/Dijkstra path extraction
```

---

## 4. Recommended Live Demo Flow (3–4 Minutes)

1. **Landing Map (30s):** Show India forest cover layer, toggle Forest Loss, open Legend.
2. **State → District Drilldown (45s):** Click a state (e.g., Karnataka), show cached metrics + 10-year trend chart, click a district to show drilldown, switch trend period dropdown.
3. **Eco-Friendly Routing (90s — Main Feature):**
   - Open **Route Comparison** tool.
   - Click map to place **Start (S)** pin → auto-advances to **Destination (D)** pin → drag a pin slightly to show adjustment.
   - Click **Generate Route** (note how the previously selected state clears automatically).
   - Compare **Fastest**, **Balanced (Recommended)**, and **Greenest** on the map and in the results table (distance km, forest crossed ha, % saved).
   - Toggle route layers in **Layer Control** (toolbar shifts cleanly out of the way).
4. **Impact & Compliance (30s):** Point out the corridor buffer selector, optional approved-boundary upload, and the distinction between compliance screening evidence and legal findings.
5. **Close (15s):** Mention honest limitations and next steps (below).

---

## 5. Key Domain Rules to Remember While Speaking

- **Say "forest area in hectares (ha)", NOT "number of trees cut."** Satellites measure canopy cover loss area and location, not individual tree counts or timber volume.
- **Keep "approved boundary" vs "buffer fallback" explicit.** They support different claims.
- **Compliance flags are evidence for review, NOT legal findings.**
- **GAUL Level 2 is districts, not city municipal polygons.** Be upfront about this proxy.
- **State CRS & resolution:** `EPSG:4326` for storage/display, GEE `pixelArea()` for accurate area calculations; Hansen GFC `30 m`, Sentinel-2 `10 m`.

---

## 6. Current Limitations & Next Steps

1. **Live GEE calibration vs. offline fixtures:** The baseline calibration table in `docs/calibration.md` was verified on offline synthetic `CostGrid` fixtures when `EE_PROJECT` wasn't set. Live GEE calibration against real Hansen/SRTM/WDPA data is next.
2. **Accuracy target (≥ 80%):** The confusion-matrix / sampling pipeline (`scripts/accuracy_assessment.py`) is built and unit-tested, but still needs **real GPS ground-truth samples** — we did not fabricate reference data.
3. **GEE `sampleRectangle` limit (262,144 px):** Wide corridors automatically downscale resolution (staying under `220,000` px) to keep routing fast and interactive.
4. **In-memory job store:** Works for single-worker local demo; PostgreSQL/PostGIS schema (`database/schema.sql`) and migration script (`scripts/db_migrate.py`) are ready for multi-worker deployment.
5. **Existing road/rail corridors:** OSM feasibility was explored (`notebooks/osm_feasibility_check.py`) as a future cost-discount layer.

---

## 7. Mock Panel Q&A

### Q1. Why can't you just tell us how many trees were cut?
**A:** Optical satellites (Sentinel-2 at 10 m, Hansen GFC at 30 m) measure **canopy cover area and location** per pixel, not individual trunks or timber volume. Reporting area lost in **hectares (ha)** is scientifically accurate and reproducible; converting that to tree counts without ground-based forest inventory data would be speculation.

### Q2. Why did you use Google Earth Engine instead of downloading all satellite images locally?
**A:** Processing multi-year Sentinel-2 and Hansen GFC rasters for all of India locally would require massive storage and compute. Our architecture is **GEE-first**: heavy raster filtering, masking, and area reductions run in Earth Engine's cloud, and we only pull down small reduced numbers, GeoJSON vectors, or bounded corridor cost grids for local A* pathfinding.

### Q3. What makes the "Eco-Friendly" route actually eco-friendly? How does the algorithm work?
**A:** We build a composite **ecological cost surface** combining:
- Continuous forest canopy cover (Hansen GFC, updated with historical loss/gain)
- Protected areas (WDPA — heavily penalized)
- Water bodies / rivers (JRC Global Surface Water)
- Terrain slope (SRTM DEM, with stricter limits for railways than roads)

We then run **A\* least-cost path search** with three `forest_weight` presets:
- **Fastest (`0.0`):** Terrain only (baseline).
- **Balanced (`2.5` or automatic knee-point):** Recommended trade-off between detour distance and forest saved.
- **Greenest (`10.0`):** Maximizes forest avoidance.

### Q4. Why is the "Fastest" route not just a straight line?
**A:** A straight line ignores mountains and rivers and doesn't reflect realistic road or railway distances. Using a **terrain-only least-cost path** (`forest_weight = 0.0`) as the baseline gives a fair comparison against Balanced and Greenest routes.

### Q5. What datasets did you use and why?
**A:**
- **Hansen Global Forest Change v1.13 (`30 m`, 2000–2024):** Consistent long-term tree cover, annual loss year, and gain across India.
- **Sentinel-2 SR Harmonized (`10 m`):** Higher-resolution imagery for two-year clearing and linear road-like change detection.
- **SRTM DEM (`USGS/SRTMGL1_003`):** Terrain slope for road/rail engineering constraints.
- **WDPA (`WCMC/WDPA/current/polygons`):** Official protected area boundaries.
- **JRC Global Surface Water:** Surface water / river crossing penalties.
- **FAO GAUL 2025 Level 1 & 2:** State and district boundaries.

### Q6. Have you achieved your 80% classification accuracy target?
**A:** Not yet with real field data — we built the complete accuracy assessment framework (`scripts/accuracy_assessment.py` and `POST /api/accuracy`) computing overall accuracy, confusion matrix, and kappa, and verified it with unit tests. We intentionally did **not** fabricate synthetic ground-truth data; validating on real documented reference samples is our next step.

### Q7. If your app flags clearing outside a boundary, does that prove illegal deforestation?
**A:** No. Our compliance output is explicitly framed as **evidence for human review**, not a legal finding. We also clearly distinguish whether the comparison used an official **approved project boundary** or a **buffer fallback** around the alignment, since they carry different evidentiary weight.

### Q8. How did you handle performance so the map doesn't freeze or leak API credentials?
**A:**
- **Server-side PNG tile proxy (`tile_server/cache.py`):** Fetches tiles from GEE on the backend and caches both Map IDs (`45 min`) and PNG bytes (`60 min`), so raw GEE `?token=` URLs never reach the browser.
- **SQLite WAL cache (`data/forestwatch.db`):** Pre-caches state/district boundaries (served gzipped) and computed metrics for instant repeat loads.
- **Async job polling:** Uncached GEE metrics run in a background thread pool so the UI stays responsive.

### Q9. What happens if a route is very long and exceeds GEE's pixel limit?
**A:** Earth Engine's `sampleRectangle` has a hard limit of `262,144` pixels. Our `_compute_adaptive_corridor` helper automatically scales grid resolution (staying under `220,000` pixels) and shrinks the corridor buffer if needed, so routes of any length inside India complete without crashing. If local routing ever fails, it falls back cleanly to a GEE detour comparison.

### Q10. Why do you show districts instead of cities?
**A:** There is no standard, ready-made city municipal polygon dataset inside GEE. We documented this decision in `docs/decisions.md` and use **FAO GAUL 2025 Level 2 (districts)** as the regional proxy.

### Q11. How does this project align with the UN SDGs?
**A:** It directly supports **SDG 15 (Life on Land)**:
- **15.1 & 15.2:** Monitoring forest cover, annual loss, and sustainable forest management.
- **15.5:** Reducing habitat fragmentation by routing around dense forests and protected areas.
- **15.9:** Integrating biodiversity/ecological value into infrastructure planning.

### Q12. What would you build next if you had more time?
**A:**
1. Collect real GPS ground-truth samples to validate the ≥ 80% accuracy target.
2. Run full live GEE calibration of the three presets across multiple Indian ecoregions.
3. Integrate existing **OpenStreetMap road/rail corridors** (cost discount to follow existing infrastructure instead of cutting new paths).
4. Add bridge/tunnel mitigation options and migrate the job store from in-memory to PostgreSQL/PostGIS for production deployment.
