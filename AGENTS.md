# AGENTS.md — ForestWatch

Guidance for any AI coding agent working in this repo. Items marked **TBD** are undecided: do not pick a value yourself, ask the team.

## Project summary

ForestWatch is a prototype (BMSIT&M, Environmental Science Project BCSP508, batch 39, 2026-27) that uses Sentinel-2 imagery to:

1. Map forest cover and detect change between two reference years, flagging new clearings and newly built roads.
2. Compare detected clearings with the approved project boundary (or a buffer around the proposed alignment) and official forest boundary layers, then report clearing outside or beyond the approved area, in hectares.
3. Assess the impact of proposed clearing: forest area lost, fragmentation indicators (patches created, change in mean patch size, wildlife corridors crossed), an ecological risk score, and at least one least-cost-path alternative route.

A railway or road alignment is the case study, but the approach should stay generic to other infrastructure types.

Targets: overall classification accuracy of at least 80% on reference samples. Maps to SDG 15 (targets 15.1, 15.2, 15.5, 15.9).

## Decisions so far

| Topic | Decision |
|---|---|
| Processing stack | Google Earth Engine **Python API** (geemap, notebooks) as the default. A few steps may run locally |
| Imagery | Sentinel-2 (10 m) |
| Repo layout | Scripts + notebooks + small web/map report |
| Final report | **Interactive** web map (folium/geemap-style), not a static document |
| Boundary data | Official layers where available; otherwise a buffer around the alignment. Record which was used for every run |
| Study area | **Chosen by the user at runtime in the app** (anywhere in India). Never hardcode one |
| Case-study infrastructure | **TBD** (synopsis suggests railway or road) |
| Reference years | **TBD** |
| ML approach | **TBD** (classical ML, deep learning, or NDVI thresholding first) |
| Web frontend framework, backend, hosting, GEE auth for the web app | **TBD** |
| City data source, 10-year trend dataset, India boundary source | **TBD** |
| Python version, dependency manager, formatter, license | **TBD** |

## Domain rules to respect

- Satellites measure **area and location** of cover loss, not the number or volume of trees felled. Never word outputs as tree counts.
- Report areas in **hectares**; state the CRS and resolution used. Use an equal-area or appropriate projected CRS for area calculations.
- Keep "approved boundary" vs "buffer fallback" explicit in outputs, since they support different claims.
- Compliance flags are evidence for review, not legal findings. Word outputs accordingly.

## Earth Engine first, local when needed

- **GEE always has priority over local processing.** Run locally only when it is clearly not viable on GEE (for example, a hard GEE limit, or an algorithm GEE cannot express). Try GEE first and record what failed before going local.
- Never pull large rasters to the local machine. If a local step is needed, bring down only the small reduced result (numbers, small vectors).
- Every local step must be listed in `docs/local-steps.md` with the reason GEE was not viable. Ask the team before adding one.
- Keep the GEE/local boundary clear in code (separate modules) and note it in each script's docstring.

## App specification

India only. No other country is in scope.

**Landing page:** a map of India's forest cover.

**Region selection (states and cities share the same behaviour):**
1. Clicking a state highlights it and opens a left pane with overall forest metrics. The pane shows a **10-year trend by default**, changeable from a dropdown.
2. Once a state is highlighted, its cities become selectable.
3. Hovering a city shows a tooltip with the city name and its current forest cover area.
4. Clicking a city opens the same left pane for that city.
5. A **search box** sits at the top of the left pane (states and cities).

**Optional, only if clearly viable:** searching named regions such as the Western Ghats or the northern plains. Current finding: not clearly viable with a ready-made GEE dataset (see `TASKS.md`, task S4). Do not build it until the team decides on a boundary source.

**Custom draw select: PAUSED.** Do not build it. Free-form area selection adds too much complexity for now. Tasks A1 to A3 in `TASKS.md` are on hold.

**Eco-friendly route generation (MAIN FEATURE, built first):** the user picks a start and destination anywhere in India, and the app generates the most eco-friendly path for construction (railway, road, etc.). The landing page is the India forest cover map with this route tool on it. Cost surface and algorithm are TBD (the synopsis proposes least-cost path analysis). Whether it runs fully in GEE is to be verified in task R2. A demo region is not required, but test on a short, known pair of points first.

**Priority:** the route feature comes before the state/city pane, search and change detection. Those are kept, not removed, but are built after the route works.

**Interactive report:** layers (forest cover, change, flagged clearings, compliance, routes) are toggleable, with area figures visible on interaction.

**Rules for study area:**
- There is no free-form study-area selection for now. The area of analysis is defined by the route's start and destination (a corridor between them) or by a selected state or city. All pipeline functions still take a geometry as a parameter, so they work for any of these.
- Do not hardcode coordinates, state names or sample regions in pipeline code. Demo or test AOIs belong in clearly labelled config or test files.

## Data sources (verified available in GEE)

- States and districts: FAO GAUL (level 1 and level 2, 2025 versions exist, plus 500 m simplified versions). GAUL level 2 is **districts, not cities**. There is no ready city-polygon dataset in GEE, so the "cities" source is **TBD**.
- 10-year forest trend: candidates are Hansen Global Forest Change (30 m, version through 2024 exists) and Dynamic World (10 m). **TBD**, and the latest Hansen version must be re-checked before use.
- Ecoregions: RESOLVE Ecoregions 2017 (846 global ecoregions, with names). It is a biodiversity ecoregion layer, not a map of "Western Ghats" or "northern plains" as people use those terms.
- India's official map boundaries may differ from international datasets in disputed areas. Which boundary source to use is **TBD**: ask before shipping a public map.

## Collaboration

Work is split into small tasks in `TASKS.md`. Before starting: claim a task (put your name and date next to it), work on one task per session, and touch only the files listed for that task. When done, tick the box and note anything that changes another task.

## Suggested structure

Adjust as the team decides. Do not restructure without asking.

```
scripts/      # reusable GEE/Python processing steps
notebooks/    # exploration and analysis, one purpose per notebook
webmap/       # interactive map report
data/         # small inputs only; large rasters stay in GEE or git-ignored
docs/         # synopsis and notes
```

## Working conventions

- Keep logic in `scripts/` and call it from notebooks, so notebooks stay readable.
- Earth Engine credentials and project IDs must never be committed. Read them from environment or local config.
- Pin or record Sentinel-2 collection, date ranges, cloud-masking method and any composite settings so runs are reproducible.
- Keep notebook outputs cleared or small before committing.
- Cite sources for any dataset or method added (the synopsis references include Dynamic World, attention U-Net variants, and the Forest (Conservation) Amendment Act, 2023).

## When unsure

Ask the team rather than assuming, especially for the TBD items above.
