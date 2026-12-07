# ForestWatch — Baseline & Eco-Weight Preset Calibration

**Covers:** `TASKS.md` Phase 10 (**B2**) & Phase 11 (**W2**)  
**Test Suite:** [`tests/test_baseline_calibration.py`](../tests/test_baseline_calibration.py)  
**Routing Module:** [`scripts/route_local.py`](../scripts/route_local.py)  
**CRS & Units:** `EPSG:4326` | Areas in **hectares (`ha`)** | Adaptive scale `600–1000 m` (under `SAFE_ROUTING_PIXELS = 220,000`)

> **Important Provenance Note (Offline Models vs. Live GEE):**  
> All quantitative metrics recorded below come from **offline synthetic terrain/forest `CostGrid` fixtures** defined in [`tests/test_baseline_calibration.py`](../tests/test_baseline_calibration.py), NOT live Google Earth Engine (`EE_PROJECT`) runs. In the current environment `EE_PROJECT` is unset, so the optional live GEE test (`test_live_gee_kochi_tuticorin_calibration_smoke`) is skipped rather than fabricated. Live GEE calibration against Hansen GFC (`UMD/hansen/global_forest_change_2025_v1_13`), SRTM (`USGS/SRTMGL1_003`), WDPA, and JRC water should be re-run once `EE_PROJECT` and Earth Engine credentials are configured.

---

## 1. Calibrated Preset Weights (`ROUTE_PRESETS`)

Defined in `scripts/route_local.py` (`ROUTE_PRESETS` and `INFRASTRUCTURE_CONFIGS['road']`, with `max_gradient_deg = 30.0`, `corridor_width_m = 60.0`, `slope_weight = 0.5`):

| Preset | Label | `forest_weight` | `ignore_ecology` | Behaviour |
|---|---|---|---|---|
| `fastest` | Fastest (Terrain Only) | `0.0` | `True` | Shortest terrain-feasible alignment respecting `max_gradient_deg` (`30°` for road) while ignoring forest/WDPA/water penalties (`B1`/`B2`). |
| `balanced` | Balanced (Recommended) | `2.5` (default) / `knee` (`auto_knee=True`) | `False` | Recommended trade-off. Uses `find_knee_weight(compute_tradeoff_sweep(...))` when `auto_knee=True`, or `2.5` when `auto_knee=False`. |
| `greenest` | Greenest (Forest Avoidance) | `10.0` | `False` | Maximum forest avoidance; accepts steeper allowable slopes (`<= 30°`) and longer outer detours to minimize forest area crossed (`ha`). |

---

## 2. Phase 10 (`B2`) — Baseline Distance & Terrain Detour Validation

Evaluated across three representative India road corridors (`infrastructure_type='road'`, `max_gradient_deg=30.0`):

1. **Kochi -> Tuticorin** (`[76.2673, 9.9312]` -> `[78.1348, 8.7642]`): Western Ghats crossing. Exact great-circle haversine distance is **242.53 km** (note: `TASKS.md` B2 cites ~200 km as a rough regional figure; road corridors between Kochi and Tuticorin span ~250–300 km depending on the ghat pass).
2. **Bengaluru -> Mysuru** (`[77.5946, 12.9716]` -> `[76.6394, 12.2958]`): Cauvery basin / rocky hillock corridor (`128.02 km` haversine; ~140 km road benchmark).
3. **Pune -> Satara** (`[73.8567, 18.5204]` -> `[74.0183, 17.6805]`): Sahyadri foothills / ghat crossing (`94.94 km` haversine; ~110 km road benchmark).

| Corridor | Scale / Grid | Haversine (km) | Normal Terrain `fastest` (km / detour) | Ridge Terrain `fastest` (km / detour) | Max Traversed Vertex Slope | Physical Bounds (`0.8x–2.0x`) & Road Factor (`1.05x–1.35x`) |
|---|---|---:|---:|---:|---:|---|
| Kochi -> Tuticorin | `1000 m` (`310x385`) | `242.53` | `250.13` (`1.031x`) | `257.86` (`1.063x`) | `<= 30.0°` (mean `2.20°`) | PASS (offline model) |
| Bengaluru -> Mysuru | `700 m` (`265x305`) | `128.02` | `128.14` (`1.001x`) | `137.00` (`1.070x`) | `<= 30.0°` (mean `2.38°`) | PASS (offline model) |
| Pune -> Satara | `600 m` (`309x182`) | `94.94` | `95.51` (`1.006x`) | `103.54` (`1.091x`) | `<= 30.0°` (mean `2.00°`) | PASS (offline model) |

---

## 3. Phase 11 (`W2`) — Preset Comparison & Trade-Off Knee Results (Offline Models)

On all three forested mountain corridor fixtures (`compute_preset_routes(..., infrastructure_type='road')`), `fastest`, `balanced`, and `greenest` produce distinct paths and strictly ordered distance vs. forest-area trade-offs:

| Corridor | Preset (`forest_weight`) | Distance (km) | Detour vs. Haversine | Extra vs. Fastest | Forest Crossed (ha) | Forest Saved vs. Fastest | Mean Slope (deg) | Impact Score |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Kochi -> Tuticorin** | `fastest` (`0.0`) | `257.86` | `1.063x` | `0.00 km (+0.0%)` | `1386.03` | `0.0%` | `2.20` | `5.395` |
| **Kochi -> Tuticorin** | `balanced` (`0.5` knee) | `286.06` | `1.179x` | `+28.20 km (+10.9%)` | `72.00` | `-94.8%` | `2.00` | `0.270` |
| **Kochi -> Tuticorin** | `balanced` (`2.5` default) | `286.09` | `1.180x` | `+28.23 km (+10.9%)` | `72.00` | `-94.8%` | — | — |
| **Kochi -> Tuticorin** | `greenest` (`10.0`) | `318.45` | `1.313x` | `+60.59 km (+23.5%)` | `0.00` | `-100.0%` | `16.44` | `0.021` |
| **Bengaluru -> Mysuru** | `fastest` (`0.0`) | `137.00` | `1.070x` | `0.00 km (+0.0%)` | `739.11` | `0.0%` | `2.38` | `5.433` |
| **Bengaluru -> Mysuru** | `balanced` (`0.5` knee / `2.5` default) | `153.71` | `1.201x` | `+16.71 km (+12.2%)` | `46.19` | `-93.8%` | `2.00` | `0.335` |
| **Bengaluru -> Mysuru** | `greenest` (`10.0`) | `178.06` | `1.391x` | `+41.06 km (+30.0%)` | `0.00` | `-100.0%` | `15.51` | `0.038` |
| **Pune -> Satara** | `fastest` (`0.0`) | `103.54` | `1.091x` | `0.00 km (+0.0%)` | `518.30` | `0.0%` | `2.00` | `5.056` |
| **Pune -> Satara** | `balanced` (`0.5` knee / `2.5` default) | `118.74` | `1.251x` | `+15.20 km (+14.7%)` | `28.79` | `-94.4%` | `2.00` | `0.286` |
| **Pune -> Satara** | `greenest` (`10.0`) | `138.73` | `1.461x` | `+35.19 km (+34.0%)` | `0.00` | `-100.0%` | `13.69` | `0.047` |

### `compute_tradeoff_sweep` + `find_knee_weight` Summary

Across `DEFAULT_TRADEOFF_WEIGHTS = [0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0]`:

- **Kochi -> Tuticorin (`kneeWeight = 0.5`):** `forest_ha` steps `1386.03` (`w=0.0`) -> `72.00` (`w=0.5..2.0`, `286.06–286.42 km`) -> `0.00` (`w=3.0..20.0`, `318.45 km`).
- **Bengaluru -> Mysuru (`kneeWeight = 0.5`):** `forest_ha` steps `739.11` (`w=0.0`) -> `46.19` (`w=0.5..3.0`, `153.71 km`) -> `0.00` (`w=5.0..20.0`, `178.06 km`).
- **Pune -> Satara (`kneeWeight = 0.5`):** `forest_ha` steps `518.30` (`w=0.0`) -> `28.79` (`w=0.5..3.0`, `118.74 km`) -> `0.00` (`w=5.0..20.0`, `138.73 km`).

Notice that on all three corridors, the default static `balanced` weight (`2.5`) selects the exact same intermediate valley alignment as the Pareto knee (`0.5`), confirming `balanced = 2.5` as a robust static fallback when `auto_knee=False`.

---

## 4. Verification Commands

```powershell
# Offline B2/W2 calibration & live-runner harness suites (live GEE test skipped cleanly when EE_PROJECT is unset)
.\.venv\Scripts\python.exe -m unittest tests.test_baseline_calibration tests.test_verify_live_harness -v

# Offline runner smoke check (mocked /api/route/compare + temporary CDP screenshot; does not mutate docs/)
.\.venv\Scripts\python.exe scripts/verify_live_gee_and_screenshots.py --mode offline-check

# Live GEE calibration (B2/W2 across all 3 corridors), docs/calibration.md live-section update,
# and headless CDP screenshot capture to docs/screenshots/after_kerala_tuticorin.png (requires EE_PROJECT)
$env:EE_PROJECT = "<your-gee-project-id>"
.\.venv\Scripts\python.exe scripts/verify_live_gee_and_screenshots.py --mode live

# Syntax & lint verification
.\.venv\Scripts\python.exe -m compileall -q tests/test_baseline_calibration.py tests/test_verify_live_harness.py scripts/verify_live_gee_and_screenshots.py
```

