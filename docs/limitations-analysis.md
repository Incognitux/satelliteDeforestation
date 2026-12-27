> **Historical snapshot (2026-12-03):** This analysis predates Phases 7–14 and the caching/security hardening updates.
> - **Now resolved in the current codebase:** Hansen GFC v1.13 (`scripts/metrics_hansen.py`, `30%` canopy threshold, `0.5 ha` MMU, `2`-year persistence metadata), local Dijkstra/A* routing with engineering constraints (`scripts/route_local.py`), server-side PNG tile proxy & TTL cache (`tile_server/cache.py`), SQLite WAL caching & PostgreSQL/PostGIS schema (`scripts/database.py`, `database/schema.sql`, `scripts/db_migrate.py`), C1–C3 change/compliance/impact endpoints, and F1 layer toggles (`#layer-tool`).
> - **Still open:** `M2` field-validated accuracy assessment (requires real GPS ground-truth samples), offline OSM road/rail corridor extract (Phase 15 `D11` deferred), live GEE baseline/preset calibration (`B2`/`W2` and `R3` screenshots), and official project/national boundary sign-off (`M4`/`D10`).

# ForestWatch — Limitations & Real-World Viability Analysis

**Date**: 2026-12-03  
**Status**: Prototype / Academic Demo  
**Not suitable for**: Regulatory compliance, legal evidence, actual route engineering

---

## 🔴 Critical Limitations

### 1. Data Quality & Methodology

| Issue | Severity | Details |
|-------|----------|---------|
| **Dynamic World ≠ Forest** | 🔴 Critical | DW Class 1 = "Trees" (any woody vegetation). Includes plantations, agroforestry, orchards, urban trees. **Not** natural forest. Overestimates forest cover by 15-30% in India. |
| **Annual Loss Detection Flawed** | 🔴 Critical | `loss = forest_t AND NOT forest_t1` detects *any* tree cover loss — harvesting, seasonal leaf-off, classification noise, not just deforestation. No minimum mapping unit, no persistence filter. |
| **No Accuracy Validation** | 🔴 Critical | Task M2 (80% accuracy target) not done. No confusion matrix, no ground truth. DW India accuracy ~70-80% for "trees" class but lower for change detection. |
| **Scale Mismatch** | 🟡 High | Adaptive scale (10m→100m) changes pixel semantics. 100m pixel = 1ha, mixes forest/non-forest. Trend data at different scales incomparable. |

### 2. Routing Algorithm (MVP Detour Method)

| Issue | Severity | Details |
|-------|----------|---------|
| **Not True Least-Cost Path** | 🔴 Critical | `create_detour_route()` samples midpoint only, creates single control point. Real LCP needs Dijkstra/A* on full cost grid. |
| **GEE `cumulativeCost` Broken** | 🟡 High | `least_cost_path_gee()` falls back to detour. GEE's `cumulativeCost` has 100km limit, memory issues, no backlink extraction. |
| **No Topology Awareness** | 🟡 High | Routes cross rivers, protected areas, steep cliffs, urban areas. No barrier layers. |
| **Corridor Width Arbitrary** | 🟡 High | Fixed 1km buffer for forest crossing. Real projects need variable width (rail=30m, highway=60m, pipeline=15m). |
| **No Engineering Constraints** | 🔴 Critical | No max gradient enforcement, no curve radius, no tunnel/bridge logic, no land acquisition cost. |

### 3. Infrastructure Type (R5) — Oversimplified

| Issue | Severity | Details |
|-------|----------|---------|
| **Slope Weight Arbitrary** | 🟡 High | `0.5 * slope_cost` — no engineering basis. Rail max gradient 1:50 (1.15°), but cost just increases linearly. |
| **No Width Difference** | 🟡 High | Same corridor width (1km) for road/rail. Rail needs 30-40m, highway 60m, affects forest crossing calc. |
| **Missing Rail Constraints** | 🔴 Critical | No curvature limits (min radius 300-600m), no tunnel cost (10-50× surface), no bridge logic. |

### 4. GEE Architecture & Scalability

| Issue | Severity | Details |
|-------|----------|---------|
| **Quota-Bound** | 🔴 Critical | Non-commercial GEE = 3000 compute units/day. 1 state metrics = ~50 units. **38 states = 1900 units**. Full precompute = impossible. |
| **Sync `.getInfo()` Calls** | 🔴 Critical | Multiple blocking `.getInfo()` in metrics.py (area, loss, trend). Each = network round-trip. 30-90s per request. |
| **No Server-Side Caching** | 🟡 High | Tile endpoint creates new MapID per request. Tokens expire. Frontend tiles fail. |
| **Thread Pool + GEE = Race Conditions** | 🟡 High | `ThreadPoolExecutor` with shared `ee` module — not thread-safe. |

### 5. Database & Caching

| Issue | Severity | Details |
|-------|----------|---------|
| **Geometry as JSON Text** | 🟡 High | No spatial index. Can't query "districts within 50km of point". Full table scan. |
| **Duplicate Metrics** | 🟡 High | Same state computed multiple times (different scales). `UNIQUE` constraint prevents overwrite but scale differs. |
| **No Cache Invalidation** | 🟡 High | If methodology changes, stale data served. No versioning. |
| **SQLite for Production?** | 🟡 High | Single writer, no connection pooling, no PostGIS. OK for demo, not prod. |

### 6. Frontend & UX

| Issue | Severity | Details |
|-------|----------|---------|
| **No Layer Control** | 🟡 High | Task F1 not done. Can't toggle forest cover, states, routes, districts. |
| **Legend ≠ Actual Data** | 🟡 High | 4-class legend but DW is binary (forest/non-forest). No density classes. |
| **No Mobile Support** | 🟡 Medium | Left pane + route tool overlap on small screens. |
| **Async UX Gaps** | 🟡 Medium | No progress for district loading. No cancel for long route jobs. |

### 7. Legal/Compliance Gaps (Phase 8 Blockers)

| Issue | Severity | Details |
|-------|----------|---------|
| **No "Approved Boundary" Source** | 🔴 Critical | Task M4 needs official project boundaries. None identified. Buffer fallback = legally meaningless. |
| **No Wildlife Corridor Data** | 🟡 High | Task R2 deferred. India has no national corridor dataset in GEE. |
| **Compliance ≠ Legal Opinion** | 🟡 High | App flags "clearing outside boundary" but disclaimer needed: not legal determination. |

---

## 🟢 What Works Well (Keep)

1. **Architecture Separation** — `scripts/` (GEE logic) vs `webmap/` (API/UI) — clean
2. **Async Metrics Polling** — UI stays responsive during 30-90s GEE calls
3. **Adaptive Scale** — Avoids timeout on large states
4. **GAUL Boundaries** — Authoritative, consistent, in GEE
5. **SQLite Caching** — Instant repeat queries
6. **Route Comparison UI** — Clear eco vs direct visual + numbers

---

## 🎯 Priority Fixes for Real Viability

### Must Fix (Before Any Real Use)
1. **Replace Dynamic World with Hansen GFC + FCD** for actual forest loss (30m, validated)
2. **Implement true LCP** — export cost grid → run Dijkstra locally (Python `networkx`/`rasterio`)
3. **Add minimum mapping unit** (0.5 ha) + persistence filter (loss confirmed 2+ years)
4. **Accuracy assessment** (Task M2) with ground truth points

### Should Fix (Production Readiness)
5. **PostgreSQL + PostGIS** — spatial queries, concurrent access
6. **Persistent tile server** (Cloud Run + GEE service account) or pre-render tiles
7. **Engineering constraints** — slope thresholds, curvature, barrier layers
8. **Infrastructure-specific corridor widths** in forest crossing calc
9. **Cache versioning** — schema + methodology hash

### Nice to Have
10. **Mobile-responsive UI** with layer control (F1)
11. **Export reports** (PDF/GeoJSON) for compliance documentation
12. **Multi-criteria cost weights** UI (slider for forest/slope/protected)

---

## 💡 Honest Verdict

| Use Case | Viability |
|----------|-----------|
| **Academic prototype / hackathon demo** | ✅ Works |
| **Internal planning tool (screening)** | 🟡 With caveats — "first pass only" |
| **Regulatory compliance / legal evidence** | ❌ **Not viable** — data & methodology insufficient |
| **Actual route engineering** | ❌ **Not viable** — missing engineering constraints |
| **Public-facing decision support** | ❌ **Misleading** — DW overestimates forest, loss detection noisy |

**Bottom line**: This is a **strong prototype** demonstrating the *concept* and *architecture*. For real-world use, the forest data source, loss detection, and routing engine need fundamental upgrades. The GEE-first architecture is correct — just the specific implementations need hardening.