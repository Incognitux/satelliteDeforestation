# ForestWatch — India Forest Cover & Eco-Friendly Routing

An interactive web application for monitoring forest cover in India and generating eco-friendly infrastructure routes using Sentinel-2 imagery via Google Earth Engine.

## 🌲 Features

- **India Forest Cover Map** — Dynamic World (10m) forest cover for 2015–2024
- **State/District Metrics** — Click any state/district for forest area, cover %, annual loss, and 10-year trend
- **Eco-Friendly Route Finder** — Place start/end points anywhere in India; computes least-cost path avoiding dense forest
- **Route Comparison** — Compare eco-route vs direct route (distance, forest crossed, impact score)
- **Search** — Find states/districts by name
- **Cached Metrics** — Pre-computed metrics stored in SQLite for instant loading

## 🏗️ Architecture

```
├── scripts/              # Reusable GEE/Python processing modules
│   ├── metrics.py        # Forest metrics computation (Dynamic World)
│   ├── cost_surface.py   # Cost surface for least-cost path
│   ├── route.py          # Route computation (Dijkstra on cost grid)
│   ├── database.py       # SQLite operations (states, districts, metrics)
│   ├── precompute_metrics.py  # Full precomputation script
│   └── precompute_demo.py     # Demo precomputation (16 states)
├── webmap/
│   ├── backend/          # FastAPI server
│   │   └── main.py       # API endpoints (/api/states, /api/districts, /api/metrics, /api/route)
│   └── frontend/         # Plain HTML/CSS/JS + Leaflet
│       ├── index.html
│       ├── style.css
│       └── app.js
├── data/
│   └── forestwatch.db    # SQLite database (git-ignored, generated)
├── notebooks/            # Exploration notebooks
└── docs/                 # Documentation
```

## 🚀 Quick Start

### Prerequisites

- Python 3.10+
- Google Cloud Project with Earth Engine API enabled
- Earth Engine service account credentials

### 1. Clone & Setup

```bash
git clone https://github.com/Incognitux/satelliteDeforestation.git
cd satelliteDeforestation
```

### 2. Create Virtual Environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
# Or manually:
pip install earthengine-api geemap fastapi uvicorn leaflet
```

### 3. Authenticate Earth Engine

```bash
# Option A: Service account (recommended for production)
export GOOGLE_APPLICATION_CREDENTIALS=/path/to/service-account.json
export EE_PROJECT=your-gcp-project-id

# Option B: User auth (development)
python -c "import ee; ee.Authenticate(); ee.Initialize(project='your-gcp-project-id')"
```

### 4. Run Backend

```bash
export EE_PROJECT=your-gcp-project-id
python -m uvicorn webmap.backend.main:app --host 0.0.0.0 --port 8000 --reload
```

### 5. Open Web App

Navigate to **http://localhost:8000**

## 📊 Pre-computing Metrics (Optional)

The app computes metrics on-demand (cached in SQLite). For instant loads, pre-compute:

### Demo (16 major states, ~30 min)

```bash
python scripts/precompute_demo.py
```

### Full (all 38 states + 700+ districts, ~50 hours in restricted mode)

```bash
python scripts/precompute_metrics.py
```

> **Note**: GEE non-commercial projects have compute quotas. The demo script covers major forested states for development.

## 🔧 Configuration

| Environment Variable | Default | Description |
|---------------------|---------|-------------|
| `EE_PROJECT` | `satellitedata-515017` | Google Cloud project ID for Earth Engine |
| `GOOGLE_APPLICATION_CREDENTIALS` | — | Path to service account JSON |

## 📡 API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/api/states` | GET | All Indian states (GAUL 2025 Level 1) |
| `/api/districts?state=X` | GET | Districts for a state (GAUL 2025 Level 2) |
| `/api/metrics` | POST | Forest metrics for geometry (cached or async) |
| `/api/metrics/status/{job_id}` | GET | Poll async metrics job |
| `/api/route` | POST | Eco-friendly route between two points |
| `/api/cache/stats` | GET | Database cache statistics |

### Example: Get State Metrics

```bash
curl -X POST http://localhost:8000/api/metrics \
  -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Point","coordinates":[77.5,12.9]},"year_start":2015,"year_end":2024,"region_type":"state","region_name":"Karnataka"}'
```

### Example: Generate Route

```bash
curl -X POST http://localhost:8000/api/route \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.5,13.5],"infrastructure_type":"road"}'
```

## 🗺️ Data Sources

| Layer | Source | Resolution | Years |
|-------|--------|------------|-------|
| State Boundaries | FAO GAUL 2025 Level 1 | — | — |
| District Boundaries | FAO GAUL 2025 Level 2 | — | — |
| Forest Cover | Dynamic World (GOOGLE/DYNAMICWORLD/V1) | 10m | 2015–2024 |
| Forest Class | Dynamic World class 1 (trees) | 10m | Annual composite |

## 📈 Metrics Computed

For any region (state, district, or custom polygon):

- **Forest Area** (hectares)
- **Forest Cover** (% of region)
- **Annual Loss** (hectares/year, average)
- **Net Change** (2015–2024, hectares)
- **10-Year Trend** (annual forest area time series)

## 🛣️ Route Algorithm

1. **Cost Surface**: Dynamic World 2024 forest = cost 10, non-forest = cost 1
2. **Least-Cost Path**: Dijkstra on 1km grid within corridor
3. **Comparison**: Eco-route vs direct line (forest crossed, distance, impact score)

## 🗂️ Database Schema

```sql
states (name, code, geometry, area_ha)
districts (state_name, name, code, geometry, area_ha)
forest_metrics (region_type, region_name, state_name, year_start, year_end, 
                forest_area_ha, forest_cover_pct, annual_loss_ha, net_change_ha, trend_data)
```

## 🛠️ Development

### Run Tests

```bash
# Backend API tests
python -m pytest tests/  # (when tests exist)

# Manual verification
python scripts/precompute_demo.py  # tests GEE + DB pipeline
```

### Add New Metrics

1. Edit `scripts/metrics.py` — add computation function
2. Update `scripts/database.py` — add schema if needed
3. Update `webmap/backend/main.py` — expose via API
4. Update `webmap/frontend/app.js` — display in UI

## 📝 License

MIT License — see [LICENSE](LICENSE) for details.

## 🤝 Contributing

1. Fork the repo
2. Create feature branch (`git checkout -b feature/amazing-feature`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing-feature`)
5. Open Pull Request

## 📚 Documentation

- [Setup Guide](docs/setup.md)
- [Manual Commands](docs/manual-commands.md)
- [Decisions Log](docs/decisions.md)
- [Local Processing Steps](docs/local-steps.md)

## 🙏 Acknowledgments

- **Google Earth Engine** — Satellite imagery platform
- **Dynamic World** — 10m land cover dataset
- **FAO GAUL** — Administrative boundaries
- **Leaflet** — Interactive maps
- **FastAPI** — Modern Python web framework

---

**Built for**: BMSIT&M Environmental Science Project BCSP508 (Batch 39, 2026-27)  
**SDG Targets**: 15.1, 15.2, 15.5, 15.9