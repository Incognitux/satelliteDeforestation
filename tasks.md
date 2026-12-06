# ForestWatch — Task Tracker

**Last updated:** 2026-12-06
**Project:** BMSIT&M Environmental Science Project BCSP508, Batch 39 (2026-27)

---

## ✅ Completed (Prototype Viable)

| Task | Description | Status |
|------|-------------|--------|
| F1 | Interactive report view with layer control panel | ✅ Done |
| R1 | Eco-friendly route tool (start/destination, road/rail) | ✅ Done |
| R2 | GEE detour routing with Hansen GFC cost surface | ✅ Done |
| R3 | Local Dijkstra/A* routing for short distances (<100km) | ✅ Done |
| M1 | Forest metrics using Hansen GFC (30m, 2000-2024) | ✅ Done |
| S1 | State boundaries (GAUL 2025 Level 1) | ✅ Done |
| S2 | District boundaries (GAUL 2025 Level 2) | ✅ Done |
| S3 | Search (states + districts) | ✅ Done |
| U1 | Clean UI inspired by Global Forest Watch | ✅ Done |
| U2 | CartoDB/OSM HOT basemap (no highways clutter) | ✅ Done |

---

## 🎯 Next Priorities (Real-World Viability)

### M2 — Accuracy Assessment with Ground Truth (Framework Ready; Blocked on Field Data)
- **Blocker:** Requires real field GPS validation data (no synthetic ground truth fabricated)
- **Approach:** Collect GPS points from field surveys, compare with Hansen forest/non-forest classification
- **Target:** ≥80% overall accuracy on reference samples
- **Files:** `scripts/accuracy_assessment.py` (implemented & unit-tested), `POST /api/accuracy` (wired)

### M4 — Boundary Source Decision ✅ (Default Documented)
- **Options:**
  - Official project boundaries (sourced from MoEFCC/state forest depts, `boundary_source = "approved_boundary"`)
  - Buffer fallback (configurable: `500m`, `1000m` default, `2000m` around alignment, `boundary_source = "buffer_fallback"`)
- **Decision (default documented, pending team sign-off):** Use official boundary GeoJSON when supplied; otherwise fall back to `1000m` default alignment buffer (`500m`/`1000m`/`2000m` configurable) and record `boundary_source` on every run.
- **Files:** `docs/boundary_source.md` (created)

### M3 — Improved Cost Surface ✅ (Implemented & Verified)
- **Implemented:** Continuous forest cover + WDPA protected areas + JRC surface water + SRTM slope in `scripts/cost_surface.py` & `scripts/metrics_hansen.py`
- **Engineering Constraints:** Road (`max_gradient_deg=30.0`, `corridor_width_m=60.0`) vs Rail (`max_gradient_deg=2.0`, `corridor_width_m=30.0`) enforced in `scripts/route_local.py`
- **Files:** `scripts/cost_surface.py`, `scripts/metrics_hansen.py`, `scripts/route_local.py`

### D1 — PostgreSQL + PostGIS Migration ✅ (Schema & Dry-Run Migrator Ready)
- **Local Store:** SQLite WAL + in-memory cache (`scripts/database.py`) for instant local reads
- **Migration:** PostGIS `database/schema.sql` + `scripts/db_migrate.py` (`--dry-run` verified against `data/forestwatch.db`; live Postgres run needs `DATABASE_URL`)
- **Files:** `database/schema.sql`, `scripts/db_migrate.py`, `scripts/database.py`

### T1 — Persistent Tile Server ✅ (TTL Tile Cache + COG Exporter Ready)
- **Backend Cache:** Thread-safe 45-min `MapIdCache` + PNG `TileByteCache` (`tile_server/cache.py`) proxied via `webmap/backend/main.py` (no raw GEE token leaks)
- **COG Export:** `scripts/export_tiles.py` (`--dry-run` verified; live GCS export needs `GCS_BUCKET` + `EE_PROJECT`)
- **Files:** `tile_server/cache.py`, `scripts/export_tiles.py`, `webmap/backend/main.py`

---

## 📋 Backlog (Lower Priority / TBD)

| Task | Description |
|------|-------------|
| S4 | Named region search (Western Ghats, etc.) — ON HOLD per AGENTS.md (needs boundary source) |
| A1-A3 | Custom draw study area (PAUSED per AGENTS.md) |
| C1 | Change detection between two reference years — ✅ Implemented (`scripts/change_detection.py`, `POST /api/change`, UI) |
| C2 | Compliance flagging (clearing outside approved boundary / buffer fallback) — ✅ Implemented (`scripts/compliance.py`, `POST /api/compliance`, UI) |
| C3 | Ecological risk score + fragmentation indicators — ✅ Implemented (`scripts/impact.py`, `POST /api/impact`, UI) |
| C4 | Least-cost-path alternative route generation — ✅ Implemented (`scripts/route_local.py`, `scripts/route.py`, `POST /api/route`, UI) |
| W1 | Web frontend framework decision — ✅ Decided (`docs/decisions.md` D7: Vanilla JS + Leaflet) |
| W2 | Backend framework decision — ✅ Decided (`docs/decisions.md` D7: FastAPI + uvicorn) |
| W3 | GEE auth for web app — ✅ Decided (`docs/decisions.md` D7: `GOOGLE_APPLICATION_CREDENTIALS` + `EE_PROJECT`, OAuth local fallback) |
| W4 | Hosting decision — ✅ Decided (`docs/decisions.md` D7: Cloud Run target) |
| P1 | Python >=3.10 (3.11–3.14), `pip` + `requirements.txt`, `ruff`, MIT — ✅ Decided (`docs/decisions.md` D9) |

---

## 🔧 Technical Debt / Cleanup

- [x] Route panel hides behind layers panel when both open (z-index overlap) (TD-1)
- [x] Remove Dynamic World legacy code (`metrics.py` unused functions) (TD-2)
- [x] Add unit tests for cost surface, routing, metrics (TD-3 — `tests/`, 41 offline tests)
- [x] Document GEE/local boundary in each script docstring (TD-4)
- [x] Add `docs/local-steps.md` for any non-GEE steps (TD-5)
- [x] Pin Sentinel-2 collection, date ranges, cloud-masking method for reproducibility (TD-6 — `docs/decisions.md` D10)
- [x] Clear notebook outputs before commit (TD-7)
- [x] Add CI/CD (GitHub Actions: lint, type-check, test) (TD-8 — `.github/workflows/ci.yml`)

---

## 📝 Notes for Next Session

- Backend runs at `http://localhost:8000` with `.\.venv\Scripts\python.exe -m webmap.backend.main` (requires `EE_PROJECT` env var for live GEE endpoints)
- Hansen GFC v1.13 (2025) is the primary dataset (`30%` canopy threshold)
- India-only scope (GAUL 2025 boundaries)
- Route tool is the **main feature** — builds first per AGENTS.md