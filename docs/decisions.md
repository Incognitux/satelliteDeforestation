# Decisions Log

Records of all DECISION items from TASKS.md.

## D1. Boundary source for states and cities
- **Status**: Decided
- **Decision**: Use FAO GAUL level 1 for states, level 2 (districts) for "cities". Cities as separate layer not needed.
- **Dataset ID**: FAO/GAUL/2015/level1 (states), FAO/GAUL/2015/level2 (districts)
- **Year**: 2015 (latest available in GEE)
- **Notes**: GAUL level 2 = districts, used as proxy for cities. No separate city polygon dataset needed.

## D2. 10-year trend metric and dataset
- **Status**: Decided
- **Decision**: Annual forest loss (hectares) as primary metric, plus % cover change and total forest area.
- **Dataset ID**: GOOGLE/DYNAMICWORLD/V1 (10 m, 2015–present)
- **Year range**: 2015–2024 (10 years)
- **Metric**: Annual loss (ha), forest cover % per year, net change
- **Notes**: Dynamic World provides annual land cover classifications. Forest class = "trees". Use annual composites.

## D3. Web stack
- **Status**: Decided
- **Frontend**: Plain HTML/CSS/JS with Leaflet (lightweight, no build step)
- **Backend**: FastAPI (Python) serving tile endpoints and API
- **Hosting**: Local dev via uvicorn; production TBD (any Python-capable host)
- **GEE auth for web app**: Service account with `GOOGLE_APPLICATION_CREDENTIALS` + `EE_PROJECT` env vars
- **Notes**: Simple, reliable, no Node.js/build toolchain. Leaflet for map, Fetch API for backend calls.

## D4. ML approach for change/clearing detection
- **Status**: Decided
- **Approach**: NDVI thresholding (basic) for MVP. Classical ML (Random Forest) as upgrade path.
- **Runs fully in GEE**: Yes — NDVI and simple thresholds run in GEE.
- **Notes**: 
  - MVP: Sentinel-2 NDVI composite per year, threshold to detect forest loss.
  - Threshold: NDVI drop > 0.3 between years + NDVI < 0.3 in later year = potential clearing.
  - Accuracy target 80% to be validated with reference samples (task M2).
  - Deep learning (attention U-Net) deferred to post-MVP.