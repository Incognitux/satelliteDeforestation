# Inputs Needed Before Moving Forward

**Canonical Task Tracker:** [`../TASKS.md`](../TASKS.md)  
**Scope:** India only (`[68.0, 6.0, 98.0, 38.0]`, `EPSG:4326`)

All offline engineering, security hardening, and verification checks (`68` total tests: `67` offline unit/security/calibration/harness tests passed, `1` live GEE smoke test skipped; `ruff` and `mypy` pass locally) are complete. The remaining open tasks (**`B2`**, **`W2`**, **`R3`**, and **`M2`**) require external credentials, live outputs, or real ground-truth data from you before they can be verified and ticked off.

---

## 1. Google Earth Engine Project & Auth (Required for `B2`, `W2`, `R3`, and `M2` GEE sampling)

> **Security rule:** Never paste service-account JSON keys, OAuth tokens, or private credentials into chat or commit them to git. Set them only in your local environment or untracked files covered by [`.gitignore`](../.gitignore).

**What to set up locally:**
1. A Google Cloud Project ID (`EE_PROJECT`) with the **Earth Engine API** enabled and registered at `earthengine.google.com`.
2. Either:
   - **Interactive OAuth (local dev):**
     ```powershell
     $env:EE_PROJECT="<your-gcp-project-id>"
     .\.venv\Scripts\python.exe init.py
     ```
   - **Service account JSON key (server/headless):**
     ```powershell
     $env:GOOGLE_APPLICATION_CREDENTIALS="C:\path\to\service-account.json"
     $env:EE_PROJECT="<your-gcp-project-id>"
     ```

**What to run or share back after setting `EE_PROJECT`:**
```powershell
.\.venv\Scripts\python.exe scripts/verify_live_gee_and_screenshots.py --mode live
.\.venv\Scripts\python.exe -m unittest tests.test_baseline_calibration -v
```
- **Outputs produced for `TASKS.md`:**
  - `B2` & `W2`: Live corridor metrics written into [`calibration.md`](calibration.md) (`test_live_gee_kochi_tuticorin_calibration_smoke` passes).
  - `R3`: Live UI screenshot saved to `docs/screenshots/after_kerala_tuticorin.png` (plus a "before" screenshot from the previous 2-route UI if needed for comparison).

---

## 2. Google Maps Reference Road Distances (Required for `B2` `<= 15%` check)

Once `verify_live_gee_and_screenshots.py --mode live` prints the live `Fastest (Terrain Only)` route lengths (`km`), provide (or verify against) Google Maps driving distances for these 3 India test pairs:

1. **Kochi -> Tuticorin:** `[76.2673, 9.9312]` -> `[78.1348, 8.7642]`
2. **Bengaluru -> Mysuru:** `[77.5946, 12.9716]` -> `[76.6394, 12.2958]`
3. **Pune -> Satara:** `[73.8567, 18.5204]` -> `[74.0183, 17.6805]`

**Acceptance criterion (`TASKS.md` `B2`):** Live `Fastest` baseline length is within `15%` of Google Maps road distance for all 3 pairs.

---

## 3. Real Ground-Truth Reference Samples (Required for `M2` `>= 80%` Accuracy Check)

> **Domain rule:** Per [`../AGENTS.md`](../AGENTS.md) and [`accuracy.md`](accuracy.md), reference samples **must** come from real, documented sources. Never synthesize or fabricate ground-truth labels.

**What to provide:**
A `.geojson` (`FeatureCollection` of `Point` features) or `.json`/`.csv` table of **at least `60–100` stratified points** inside India (`lon` in `[68.0, 98.0]`, `lat` in `[6.0, 38.0]`, max `2,000` points per `POST /api/accuracy` request) collected via visual interpretation (Google Earth Pro / QGIS / Collect Earth) or a documented reference dataset (e.g., Geo-Wiki, NRSC Bhuvan LULC).

### Required Format (`scripts/accuracy_assessment.py` & `POST /api/accuracy`)

- **Option A — GeoJSON `FeatureCollection`:**
  ```json
  {
    "type": "FeatureCollection",
    "features": [
      {
        "type": "Feature",
        "geometry": { "type": "Point", "coordinates": [76.95, 10.12] },
        "properties": { "label": 1 }
      },
      {
        "type": "Feature",
        "geometry": { "type": "Point", "coordinates": [77.80, 9.10] },
        "properties": { "label": 0 }
      }
    ]
  }
  ```
- **Option B — JSON records (or CSV convertible to JSON):**
  ```json
  [
    { "lon": 76.95, "lat": 10.12, "label": 1 },
    { "lon": 77.80, "lat": 9.10, "label": 0 }
  ]
  ```

**Field & provenance details to include with the file:**
- **`label` values:** `1` = forest (`>= 30%` tree canopy cover), `0` = non-forest (note: `label_property` must not be named `"predicted_label"`).
- **Target year:** e.g., `2024` (supported range: `2000–2024` for Hansen GFC `UMD/hansen/global_forest_change_2025_v1_13` at `30 m`).
- **Documentation fields for [`accuracy.md`](accuracy.md):**
  - Reference source name / URL / dataset citation
  - Total sample count & stratification (e.g., `50` forest / `50` non-forest)
  - Collection method (e.g., visual interpretation of 2024 high-res imagery in Google Earth Pro / QGIS)
  - Optional independent cross-check source (e.g., FSI ISFR / NRSC Bhuvan)

---

## 4. Optional / Nice-to-Have Inputs

- **Official `approved_boundary` GeoJSON (`M4` real-world demo):** If you have a real MoEFCC PARIVESH or state forest department clearance polygon (`.geojson` / `.json`, `<= 500 KB`), you can upload it in the Route Tool's **Impact & Compliance Review** panel to test `"approved_boundary"` mode alongside the `"buffer_fallback"` (`1000 m` default) mode.
- **India National Map Boundary Policy Sign-off (`D10` / [`boundary_source.md`](boundary_source.md)):** Before publishing any public-facing map, confirm whether `FAO/GAUL/2025/level1` & `level2` are acceptable for prototype demos or whether an official Survey of India boundary layer will be substituted.
- **Static Sample-Import CLI (if you want me to build it next):** Let me know if you want a helper script (`scripts/run_accuracy_from_file.py`) that generates a blind stratified point template for QGIS/Google Earth and writes your `M2` results directly into [`accuracy.md`](accuracy.md).

---

## 5. Quick Readiness Checklist

- [ ] `EE_PROJECT` created, Earth Engine API enabled, and local auth completed via `init.py` or `GOOGLE_APPLICATION_CREDENTIALS`
- [ ] `scripts/verify_live_gee_and_screenshots.py --mode live` executed (or terminal output + screenshots shared)
- [ ] Google Maps road distances noted for the 3 `B2` corridors (`<= 15%` check)
- [ ] Real `M2` reference points file (`.geojson` / `.csv`) + source/year/method notes ready
