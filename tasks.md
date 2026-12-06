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

### M2 — Accuracy Assessment with Ground Truth
- **Blocker:** Requires field validation data
- **Approach:** Collect GPS points from field surveys, compare with Hansen forest/non-forest classification
- **Target:** ≥80% overall accuracy on reference samples
- **Files:** `scripts/accuracy_assessment.py` (new)

### M4 — Boundary Source Decision
- **Options:**
  - Official project boundaries (need to source from MoEFCC/state forest depts)
  - Buffer fallback (configurable: 500m, 1km, 2km around alignment)
- **Decision needed:** Which to use as default? Document source for every run.
- **Files:** `docs/boundary_source.md` (new)

### M3 — Improved Cost Surface
- **Current:** Binary forest/non-forest (cost 1 vs 100)
- **Target:** Continuous forest density + distance transform
- **Add:** Slope, rivers, protected areas, urban as cost layers
- **Infrastructure-specific:** Road (max 30° gradient) vs Rail (max 2° gradient)
- **Files:** `scripts/cost_surface.py`, `scripts/route_local.py`

### D1 — PostgreSQL + PostGIS Migration
- **Why:** In-memory job store doesn't scale; need spatial queries, concurrent access
- **Schema:** regions, metrics_cache, routing_jobs, routes
- **Deploy:** Cloud SQL or self-hosted
- **Files:** `database/`, `scripts/db_migrate.py` (new)

### T1 — Persistent Tile Server
- **Problem:** GEE map tokens expire (~1-2 hours), breaking embedded maps
- **Solution:** Cloud Run service with service account, pre-rendered tiles or on-demand with caching
- **Alternative:** Use `geemap` export to COG + serve via Cloud Storage + Cloud CDN
- **Files:** `tile_server/`, `scripts/export_tiles.py` (new)

---

## 📋 Backlog (Lower Priority / TBD)

| Task | Description |
|------|-------------|
| S4 | Named region search (Western Ghats, etc.) — needs boundary source |
| A1-A3 | Custom draw study area (PAUSED per AGENTS.md) |
| C1 | Change detection between two reference years |
| C2 | Compliance flagging (clearing outside approved boundary) |
| C3 | Ecological risk score + fragmentation indicators |
| C4 | Least-cost-path alternative route generation |
| W1 | Web frontend framework decision (React? Vue? Svelte? Stay vanilla?) |
| W2 | Backend framework decision (FastAPI is current; keep or change?) |
| W3 | GEE auth for web app (service account vs user OAuth) |
| W4 | Hosting decision (Cloud Run, Vercel, Netlify, self-hosted) |
| P1 | Python version pin, dependency manager (uv? poetry? pip-tools?), formatter (ruff? black?), license |

---

## 🔧 Technical Debt / Cleanup

- [ ] Route panel hides behind layers panel when both open (z-index overlap)
- [ ] Remove Dynamic World legacy code (`metrics.py` unused functions)
- [ ] Add unit tests for cost surface, routing, metrics
- [ ] Document GEE/local boundary in each script docstring
- [ ] Add `docs/local-steps.md` for any non-GEE steps
- [ ] Pin Sentinel-2 collection, date ranges, cloud-masking method for reproducibility
- [ ] Clear notebook outputs before commit
- [ ] Add CI/CD (GitHub Actions: lint, type-check, test)

---

## 📝 Notes for Next Session

- Backend runs at `http://localhost:8000` with `.venv/bin/python -m webmap.backend.main`
- GEE project: `satellitedata-515017`
- Hansen GFC v1.13 (2025) is the primary dataset
- India-only scope (GAUL 2025 boundaries)
- Route tool is the **main feature** — builds first per AGENTS.md