# ForestWatch — Team Handoff Document

**Project:** BMSIT&M Environmental Science Project BCSP508, Batch 39 (2026-27)
**Repo:** `satelliteDeforestation`
**Last updated:** 2026-12-06

---

## 🎯 Project Summary

ForestWatch is an interactive web map for monitoring forest cover in India and generating eco-friendly infrastructure routes (roads, railways). It uses **Google Earth Engine (GEE)** with **Hansen Global Forest Change (GFC v1.13, 2025)** as the primary dataset.

**Core features (working):**
1. India forest cover map (2024) with 10-year trend charts
2. State/district boundaries (GAUL 2025) with search
3. **Eco-friendly route tool** — pick start/destination, get least-cost path avoiding forests
4. Layer control panel (forest cover, forest loss, boundaries, routes)
5. Clean GFW-inspired UI with OSM Humanitarian basemap

**Scope:** India only. No other countries.

---

## 🏗 Architecture

```
webmap/
├── backend/          # FastAPI server
│   └── main.py       # API endpoints, GEE init, job queue
├── frontend/         # Vanilla JS + Leaflet
│   ├── index.html    # Map + 3 panes (metrics, route, layers)
│   ├── style.css     # GFW-inspired design system
│   └── app.js        # Map logic, UI state, API calls
scripts/              # Reusable GEE/Python processing
├── metrics_hansen.py # Forest metrics (Hansen GFC)
├── route_local.py    # Local Dijkstra/A* routing
├── route.py          # GEE detour routing
├── cost_surface.py   # Cost surface creation
└── database.py       # SQLite cache (MVP)
notebooks/            # Exploration (keep outputs cleared)
data/                 # Small inputs only (git-ignored large files)
docs/                 # Synopsis, notes
```

---

## 🚀 Quick Start

### Prerequisites
- Python 3.11+
- GEE account with project `satellitedata-515017`
- Earth Engine Python API authenticated

### Setup
```bash
cd satelliteDeforestation
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt  # or pip install fastapi uvicorn ee geemap leaflet
```

### Run Backend
```bash
.venv/bin/python -m webmap.backend.main
# Serves at http://localhost:8000
```

### GEE Auth (one-time)
```bash
earthengine authenticate --project=satellitedata-515017
# Or set GOOGLE_APPLICATION_CREDENTIALS env var
```

---

## 🔑 Key Configuration

| Setting | Value | Location |
|---------|-------|----------|
| GEE Project | `satellitedata-515017` | `main.py:43` |
| India Bounds | `[68, 6, 98, 38]` | `main.py:44` |
| Tree Cover Threshold | `30%` | `metrics_hansen.py:28`, `main.py:52` |
| Min Mapping Unit | `0.5 ha` | `metrics_hansen.py:29` |
| Persistence Years | `2` | `metrics_hansen.py:30` |
| Forest Corridor Width | `2000m` | `main.py:53`, `route_local.py:416` |
| Routing Scale | `100m` | `main.py:407` |

---

## 📡 API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check |
| GET | `/api/states` | State boundaries (GeoJSON) |
| GET | `/api/districts?state=X` | District boundaries for state |
| POST | `/api/metrics` | Async forest metrics job (Hansen GFC) |
| GET | `/api/metrics/status/{job_id}` | Poll job status |
| POST | `/api/route` | Generate eco-friendly route |
| GET | `/tiles/forest-cover/{z}/{x}/{y}.png` | Forest cover tiles (Hansen) |
| GET | `/tiles/forest-loss/{z}/{x}/{y}.png` | Forest loss tiles (Hansen) |
| GET | `/tiles/cost-surface/{z}/{x}/{y}.png` | Cost surface tiles |

---

## 🗺 Frontend Structure

### Panes (slide-in from edges)
- **Left (`#left-pane`)**: Forest metrics + search + trend chart
- **Right (`#route-tool`)**: Route tool (start/end, infra type, generate)
- **Right (`#layer-tool`)**: Layer control (base, forest, loss, boundaries, routes)

### FABs (bottom-right)
- `🛤️` — Toggle route tool
- `🗂️` — Toggle layer control

### Key JS State (`app.js`)
```js
state = {
  map: L.Map,
  layers: { base, forestCover, forestLoss, states, districts, route, routeDirect, startMarker, endMarker },
  ui: { leftPaneOpen, routeToolOpen, routeMode, placingPoint, selectedState, selectedDistrict, layerToolOpen },
  data: { states, districts },
  metricsJob: null
}
```

---

## 🌲 Hansen GFC Details

**Dataset:** `UMD/hansen/global_forest_change_2025_v1_13`
- `treecover2000` — % canopy cover in 2000 (0-100)
- `loss` — Forest loss 2000-2024 (1 = loss)
- `gain` — Forest gain 2000-2024 (1 = gain)
- `lossyear` — Year of loss (1-24 = 2001-2024)
- `datamask` — Data quality mask

**Forest definition:** `treecover2000 >= 30%` AND `datamask == 1`
**Loss detection:** Annual `lossyear` with MMU (0.5 ha = ~6 pixels) + persistence filter

---

## 🛣 Routing Implementation

### Two Modes
1. **GEE Detour (default, all distances)** — `compute_route_gee_hansen()`
   - Creates cost surface in GEE (forest cost 1-100 + slope for rail)
   - Samples midpoint cost, creates perpendicular detour
   - Returns eco vs direct route comparison

2. **Local Dijkstra/A* (distances < 100km)** — `compute_route_local()`
   - Exports cost grid via `sampleRectangle` (262k pixel limit)
   - Runs Dijkstra/A* locally with `networkx`
   - Engineering constraints: max gradient, corridor width

### Cost Surface
- **Road:** Forest cost (1-100) only
- **Rail:** Forest cost + 0.5 × slope cost (max 2° gradient)
- **Scale:** 100m (reduces pixels 11× vs 30m native)

---

## 💾 Database (MVP: SQLite)

**File:** `forestwatch.db` (git-ignored)
**Tables:**
- `metrics_cache` — region_type, region_name, year_start, year_end, metrics_json, computed_at
- `regions` — region_type, name, state_name, geometry (GeoJSON)

**Use:** Caches metrics for instant repeat queries. Falls back to async GEE job if not cached.

---

## 🎨 Design System (CSS Variables)

```css
:root {
  --forest-dark: #1b4d36;
  --forest-main: #2d6a4f;
  --forest-light: #40916c;
  --forest-pale: #e8f5e9;
  --bg: #f5f7f6;
  --bg-elevated: #ffffff;
  --text-primary: #1a1c1e;
  --text-secondary: #5a5e62;
  --text-muted: #94989b;
  --border: #e0e3e2;
  --radius: 8px;
  --shadow: 0 2px 8px rgba(0,0,0,0.08);
}
```

**Basemap:** OSM Humanitarian (HOT) — `https://{s}.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png`
- Clean, minimal highways, no API key, no watermarks

---

## ⚠️ Known Issues / Gotchas

| Issue | Workaround |
|-------|------------|
| GEE map tokens expire ~1-2 hrs | Refresh page; long-term: persistent tile server (T1) |
| `sampleRectangle` 262k pixel limit | Local routing limited to ~2km buffer, 100m scale |
| No city polygons in GEE | Districts only (GAUL Level 2); city search TBD |
| Dynamic World code unused | Remove `metrics.py` legacy functions |
| In-memory job queue | Doesn't survive restart; migrate to Redis/Postgres |

---

## 📋 Team Workflow (from AGENTS.md)

1. **Claim a task** in `tasks.md` (name + date)
2. **Work on one task per session**
3. **Touch only files listed** for that task
4. **When done:** tick box, note cross-task impacts
5. **Ask before** adding local steps (doc in `docs/local-steps.md`)
6. **Never hardcode** coordinates, state names, sample regions in pipeline code

---

## 🔗 Key Files to Know

| File | Purpose |
|------|---------|
| `AGENTS.md` | Project rules, decisions, conventions |
| `tasks.md` | Task tracker (this file) |
| `webmap/backend/main.py` | API, GEE init, routing logic |
| `webmap/frontend/app.js` | Map, UI, panes, search, routing |
| `webmap/frontend/style.css` | Design system, components |
| `scripts/metrics_hansen.py` | All forest metrics (Hansen GFC) |
| `scripts/route_local.py` | Local Dijkstra/A*, cost grid export |
| `scripts/cost_surface.py` | Cost surface creation |
| `scripts/database.py` | SQLite cache |

---

## 🧪 Testing Checklist

Before committing:
- [ ] Backend starts: `.venv/bin/python -m webmap.backend.main`
- [ ] Health check: `curl localhost:8000/health`
- [ ] States load: `curl localhost:8000/api/states | jq '.features | length'`
- [ ] Route works: POST `/api/route` with start/end in India
- [ ] Frontend loads at `http://localhost:8000`
- [ ] No console errors in browser DevTools
- [ ] Notebook outputs cleared
- [ ] No secrets committed (`.env`, credentials, GEE keys)

---

## 📞 Contacts / References

- **Synopsis:** `docs/synopsis.pdf` (project requirements)
- **Hansen GFC paper:** Hansen et al. 2013, *Science*
- **Dynamic World:** Brown et al. 2022, *Nature Scientific Data*
- **GAUL boundaries:** FAO GeoNetwork
- **Global Forest Watch:** https://www.globalforestwatch.org/ (design inspiration)

---

## 🚢 Deployment Notes (Future)

- **Backend:** Cloud Run (container) with service account for GEE
- **Frontend:** Static hosting (Cloud Storage + CDN, or Vercel/Netlify)
- **Database:** Cloud SQL (PostgreSQL + PostGIS)
- **Tiles:** Pre-render to COG → Cloud Storage + Cloud CDN, or on-demand tile server
- **Auth:** Service account for GEE; consider user OAuth for personalized features