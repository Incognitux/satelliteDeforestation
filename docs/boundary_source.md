# M4 — Boundary Source Decision & Compliance Rules

**Task:** M4 (Boundary Source Decision)  
**Status:** Selected Default Documented (Pending Team Sign-off)  
**Scope:** India only (`INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]`)

---

## 1. Selected Default Policy

ForestWatch supports two boundary modes for corridor impact and clearing-compliance comparison, with **explicit provenance recorded on every run**:

1. **Primary Mode (`boundary_source = "approved_boundary"`):**
   - Used whenever an official project alignment boundary or forest clearance boundary GeoJSON is supplied by the user/operator (sourced from MoEFCC PARIVESH / state forest department records / official DPR).
   - Clearing detected outside or beyond the supplied polygon is flagged against the approved project footprint.

2. **Fallback Mode (`boundary_source = "buffer_fallback"`):**
   - Used automatically when no official MoEFCC or state forest boundary layer is supplied.
   - Generates a symmetric geodesic buffer around the proposed infrastructure alignment (`LineString`) with configurable width:
     - `500 m` (narrow / urban-constrained screening)
     - `1000 m` (**default** fallback buffer for route screening)
     - `2000 m` (wide screening corridor; note: currently used as `FOREST_CORRIDOR_WIDTH_M = 2000` in `webmap/backend/main.py` and `scripts/route_local.py` to ensure pixel coverage at 30 m Hansen GFC scale)
   - Note: Engineering right-of-way (RoW) widths in `RoutingConfig` (`INFRASTRUCTURE_CONFIGS` in `scripts/route_local.py`) remain separate (`60 m` for road, `30 m` for rail, `20 m` for pipeline, `40 m` for transmission) and do not replace the compliance/screening boundary width.

### Required Run Metadata

Every metrics, route-impact, and compliance output payload MUST record:

```json
{
  "boundary_source": "approved_boundary | buffer_fallback",
  "buffer_width_m": 1000,
  "boundary_reference": "<MoEFCC/state layer ID or 'symmetric alignment buffer'>",
  "area_unit": "ha",
  "crs": "EPSG:4326",
  "resolution_m": 30
}
```

Keeping `boundary_source` explicit ensures `"approved_boundary"` and `"buffer_fallback"` are never conflated in downstream reports, because only an official boundary supports boundary-exceedance screening.

---

## 2. Domain Rules (Mandatory — from `AGENTS.md`)

All outputs, API payloads, map tooltips, and exported reports derived from boundary comparisons MUST adhere to these domain rules:

1. **Area & Location Only — Never Tree Counts:**
   - Satellite products (Hansen GFC 30 m, Sentinel-2 10 m) measure **canopy cover area (in hectares) and spatial location of cover loss**, not individual tree counts or timber volume.
   - Never word outputs as "trees felled", "number of trees lost", or timber volume.

2. **Hectares with CRS & Resolution Stated:**
   - Report all land and forest cover areas in **hectares (`ha`)**.
   - State the **CRS** (`EPSG:4326` for geometry exchange; geodesic `ee.Image.pixelArea().divide(10000)` / `geometry.area() / 10000` in `scripts/metrics_hansen.py`) and **spatial resolution** (`30 m` for Hansen GFC `UMD/hansen/global_forest_change_2025_v1_13`, `10 m` for Sentinel-2 `COPERNICUS/S2_SR_HARMONIZED`).

3. **Explicit Distinction Between Approved Boundary and Buffer Fallback:**
   - Display a prominent label in the UI/report indicating whether `"approved_boundary"` or `"buffer_fallback"` (with exact `buffer_width_m`) was used.
   - A buffer fallback is a **spatial screening approximation**, not an official forest clearance boundary.

4. **Compliance Flags Are Evidence for Review, Not Legal Findings:**
   - Any detected clearing outside an approved boundary (or inside a protected area `WCMC/WDPA/current/polygons`) MUST be framed as **"flagged clearing for field/regulatory review"** — never as a legal determination, violation ruling, or statutory compliance certificate (e.g., under the Forest (Conservation) Amendment Act, 2023).

---

## 3. Open Team Sign-Off Items

- **Official MoEFCC / State Forest Boundary Ingestion Format:** Confirm accepted schema/CRS for user-uploaded `approved_boundary` GeoJSON/Shapefile inputs.
- **India National Map Boundary Source (Disputed Areas):** `webmap/backend/main.py` currently uses `FAO/GAUL/2025/level1` and `FAO/GAUL/2025/level2` for states/districts. International datasets may differ from Survey of India boundaries in disputed regions; team sign-off is required before publishing any public-facing national map.
- **Standardizing Corridor Buffer vs. Screening Buffer:** Align `FOREST_CORRIDOR_WIDTH_M = 2000` (`webmap/backend/main.py:105`) with the configurable `500 m` / `1000 m` (default) / `2000 m` fallback selector in the route/compliance API.
