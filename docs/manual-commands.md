# ForestWatch — Manual Commands Reference

Quick reference for development and testing commands.

---

## Backend Server

### Start Backend
```bash
cd /home/incognitux/Projects/devStuff/satelliteDeforestation
export EE_PROJECT=satellitedata-515017
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -m uvicorn webmap.backend.main:app --host 0.0.0.0 --port 8000
```

### Start Backend with Auto-Reload (Development)
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -m uvicorn webmap.backend.main:app --host 0.0.0.0 --port 8000 --reload
```

### Stop Backend
```bash
pkill -f "uvicorn webmap.backend.main:app"
```

---

## API Testing

### Health Check
```bash
curl http://localhost:8000/health
```

### States (GAUL 2025 Level 1)
```bash
curl http://localhost:8000/api/states
```

### Districts for a State (GAUL 2025 Level 2)
```bash
curl "http://localhost:8000/api/districts?state=Maharashtra"
```

### Forest Metrics (Cached - Instant)
```bash
curl -X POST http://localhost:8000/api/metrics \
  -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Point","coordinates":[77.5,12.9]},"year_start":2015,"year_end":2024,"region_type":"state","region_name":"Karnataka"}'
```

### Forest Metrics (Async - For Uncached Regions)
```bash
curl -X POST http://localhost:8000/api/metrics \
  -H "Content-Type: application/json" \
  -d '{"geometry":{"type":"Polygon","coordinates":[[[77,12],[78,12],[78,13],[77,13],[77,12]]]},"year_start":2015,"year_end":2024}'
```

### Poll Async Metrics Job
```bash
curl http://localhost:8000/api/metrics/status/{job_id}
```

### Eco-Friendly Route
```bash
curl -X POST http://localhost:8000/api/route \
  -H "Content-Type: application/json" \
  -d '{"start":[77.5,12.9],"end":[78.5,13.5],"infrastructure_type":"road"}'
```

### Cache Statistics
```bash
curl http://localhost:8000/api/cache/stats
```

---

## Database Queries

### List All States in Database
```bash
sqlite3 data/forestwatch.db "SELECT name FROM states ORDER BY name;"
```

### States with Cached Metrics
```bash
sqlite3 data/forestwatch.db "SELECT DISTINCT region_name FROM forest_metrics WHERE region_type='state' ORDER BY region_name;"
```

### Count Cached Metrics
```bash
sqlite3 data/forestwatch.db "SELECT COUNT(*) FROM forest_metrics;"
```

### Detailed Metrics for States
```bash
sqlite3 data/forestwatch.db "SELECT region_type, region_name, state_name, forest_area_ha, forest_cover_pct, annual_loss_ha, net_change_ha FROM forest_metrics WHERE region_type='state' ORDER BY region_name;"
```

### Remaining States (Not Yet Computed)
```bash
sqlite3 data/forestwatch.db "
SELECT name FROM states WHERE name NOT IN (
  SELECT DISTINCT region_name FROM forest_metrics WHERE region_type='state'
) ORDER BY name;
"
```

### Check Cache Stats via Python
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -c "
from scripts.database import get_metrics_stats
print(get_metrics_stats())
"
```

---

## Precomputation

### Full Precomputation (All States + Districts)
⚠️ **SLOW** — GEE restricted mode (~10 min/state, ~50 hours for districts)
```bash
export EE_PROJECT=satellitedata-515017
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python scripts/precompute_metrics.py
```

### Demo Precomputation (16 Major States + 5 Districts Each)
✅ **FASTER** — ~30-60 minutes
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python scripts/precompute_demo.py
```

### Stop Precomputation
```bash
pkill -f "precompute_metrics.py"
```

### Check Precomputation Progress
```bash
# Current state count
sqlite3 data/forestwatch.db "SELECT COUNT(DISTINCT region_name) FROM forest_metrics WHERE region_type='state';"

# Remaining states
sqlite3 data/forestwatch.db "
SELECT name FROM states WHERE name NOT IN (
  SELECT DISTINCT region_name FROM forest_metrics WHERE region_type='state'
) ORDER BY name;
"
```

---

## Frontend

### Access Web App
Open in browser: **http://localhost:8000**

### Frontend Files Location
- HTML: `webmap/frontend/index.html`
- CSS: `webmap/frontend/style.css`
- JS: `webmap/frontend/app.js`

---

## GEE Authentication

### Check Current Project
```bash
echo $EE_PROJECT
```

### Authenticate GEE (First Time)
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -c "
import ee
ee.Authenticate()
ee.Initialize(project='satellitedata-515017')
print('Authenticated!')
"
```

### Test GEE Connection
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -c "
import ee
ee.Initialize(project='satellitedata-515017')
print('EE OK')
fc = ee.FeatureCollection('FAO/GAUL/2025/level1').filter(ee.Filter.eq('GAUL0_NAME', 'India'))
print('States:', fc.size().getInfo())
"
```

---

## Project Structure

```
satelliteDeforestation/
├── scripts/
│   ├── metrics.py          # Forest metrics computation
│   ├── cost_surface.py     # Cost surface for routing
│   ├── route.py            # Least-cost path routing
│   ├── database.py         # SQLite database operations
│   ├── precompute_metrics.py  # Full precomputation
│   └── precompute_demo.py      # Demo precomputation
├── webmap/
│   ├── backend/
│   │   └── main.py         # FastAPI backend
│   └── frontend/
│       ├── index.html      # Main HTML
│       ├── style.css       # Styles
│       └── app.js          # Map application
├── data/
│   └── forestwatch.db      # SQLite database
└── docs/
    ├── manual-commands.md  # This file
    ├── decisions.md        # Project decisions
    ├── local-steps.md      # Local processing log
    └── setup.md            # Setup guide
```

---

## Common Issues

### "Waiting for localhost..." in Browser
**Cause**: Forest cover tile layer generates temporary GEE tokens that expire.
**Fix**: Forest cover layer is disabled by default in `app.js`. Uncomment line 88 to enable (requires persistent tile server).

### GEE Quota Exceeded / Restricted Mode
**Symptom**: `UserWarning: Your project has exceeded its noncommercial compute quota`
**Impact**: ~10 min per state computation
**Workaround**: Use demo precomputation for development

### ModuleNotFoundError: No module named 'ee'
**Fix**: Use venv python:
```bash
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python ...
```

### Port 8000 Already in Use
```bash
pkill -f "uvicorn webmap.backend.main:app"
# Then restart
```

---

## Quick Start (New Terminal)

```bash
# 1. Start backend
cd /home/incognitux/Projects/devStuff/satelliteDeforestation
export EE_PROJECT=satellitedata-515017
/home/incognitux/Projects/devStuff/satelliteDeforestation/.venv/bin/python -m uvicorn webmap.backend.main:app --host 0.0.0.0 --port 8000 &

# 2. Test API
curl http://localhost:8000/health

# 3. Open browser
# http://localhost:8000
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `EE_PROJECT` | `satellitedata-515017` | Google Cloud project for Earth Engine |

Set in shell or `.env` file:
```bash
export EE_PROJECT=your-project-id
```