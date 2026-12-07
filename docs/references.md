# References & Datasets

**Project:** ForestWatch (BMSIT&M Environmental Science Project BCSP508, Batch 39, 2026–27)  
**Related Docs:** [`future_work.md`](future_work.md) · [`decisions.md`](decisions.md) · [`boundary_source.md`](boundary_source.md) · [`local-steps.md`](local-steps.md)

---

## 1. Route Planning, Multi-Objective Optimization & Mitigation Literature

1. **Wu & Li (2022) — Linear Infrastructure Route Planning Model**  
   Wu, S., & Li, B. V. (2022). Sustainable linear infrastructure route planning model to balance conservation and socioeconomic development. *Biological Conservation*, 266, 109449. DOI: `10.1016/j.biocon.2022.109449`  
   - **Relevance:** Formulates a GIS-based least-cost path analysis (LCPA) framework integrating ecosystem importance, biodiversity conservation, environmental risks, economic costs, social costs, and socioeconomic benefits into weighted spatial resistance maps. Directly informs ForestWatch's composite ecological cost surface (`scripts/cost_surface.py`, `scripts/metrics_hansen.py`) and multi-tier ecological weighting roadmap in [`future_work.md`](future_work.md).

2. **Pareto-Based Alignment Optimisation**  
   - Zhang, H., Pu, H., Schonfeld, P., Song, T., Li, W., Wang, J., & Hu, J. (2020). Multi-objective railway alignment optimization considering costs and environmental impacts. *Applied Soft Computing*, 89, 106105. DOI: `10.1016/j.asoc.2020.106105`  
   - Yang, N., Kang, M.-W., Schonfeld, P., & Jha, M. K. (2014). Multi-objective highway alignment optimization incorporating preference information. *Transportation Research Part C: Emerging Technologies*. DOI: `10.1016/j.trc.2013.12.010`  
   - **Relevance:** Demonstrates multi-objective Pareto-optimal alignment generation balancing capital/earthwork costs against ecological disturbance and protected-zone avoidance under engineering constraints. Provides the theoretical basis for ForestWatch's route comparison trade-offs (distance vs. forest area crossed in `ha`, knee-point selection for balanced alignments, and future 3D/curvature optimization).

3. **WII Eco-Friendly Measures Guidelines (2016)**  
   Wildlife Institute of India (WII). (2016). *Eco-friendly Measures to Mitigate Impacts of Linear Infrastructure on Wildlife*. Wildlife Institute of India, Dehradun, India.  
   - **Relevance:** India's benchmark technical manual (developed with MoEF&CC, NHAI, MoRTH, and The World Bank) advocating proactive avoidance ("Development without Destruction") before mitigation engineering for roads, railways, and power lines, plus structural crossings (wildlife overpasses/eco-ducts, underpasses, and viaducts). Grounds ForestWatch's WDPA/corridor avoidance (`scripts/cost_surface.py`, `scripts/impact.py`) and planned bridge/tunnel mitigation modeling in [`future_work.md`](future_work.md).

---

## 2. Earth Observation & Geospatial Datasets (Google Earth Engine)

All datasets below are pinned in [`decisions.md`](decisions.md) (`D10`) and used within India bounds (`[68.0, 6.0, 98.0, 38.0]`) with `EPSG:4326` geometry exchange and areas computed in hectares (`ha`).

| Dataset | GEE Asset / Collection ID | Resolution & Key Parameters | Primary Citation / Source | Role in ForestWatch |
|---|---|---|---|---|
| **Hansen Global Forest Change (v1.13)** | `UMD/hansen/global_forest_change_2025_v1_13` | `30 m`; `treecover2000 >= 30%`, `datamask == 1`, `lossyear` (`2001–2024`), `0.5 ha` MMU, `2`-yr persistence | Hansen, M. C., Potapov, P. V., Moore, R., et al. (2013). High-Resolution Global Maps of 21st-Century Forest Cover Change. *Science*, 342(6160), 850–853. DOI: `10.1126/science.1244693` | Primary forest cover, annual loss (`2000–2024`), fragmentation (`scripts/impact.py`), and routing cost grid (`scripts/metrics_hansen.py`) |
| **Sentinel-2 Surface Reflectance (Harmonized)** | `COPERNICUS/S2_SR_HARMONIZED` | `10 m`; `CLOUDY_PIXEL_PERCENTAGE < 20`, QA60/SCL cloud mask, annual `.median()` composite | European Space Agency (ESA) Copernicus Sentinel-2 MSI Level-2A | Two-year NDVI change detection and linear road-like clearing screening (`scripts/change_detection.py`) |
| **Dynamic World** | `GOOGLE/DYNAMICWORLD/V1` | `10 m`; near-real-time (`2015–present`), `"trees"` class | Brown, C. F., Brumby, S. P., Guzder-Williams, B., et al. (2022). Dynamic World, Near real-time global 10 m land use land cover mapping. *Scientific Data*, 9, 251. DOI: `10.1038/s41597-022-01307-4` | Legacy/fallback trend & forest metrics (`scripts/metrics.py`, `use_hansen=False`) |
| **SRTM Digital Elevation Model** | `USGS/SRTMGL1_003` | `30 m`; slope derived via `ee.Terrain.slope()` | Farr, T. G., Rosen, P. A., Caro, E., et al. (2007). The Shuttle Radar Topography Mission. *Reviews of Geophysics*, 45, RG2004. DOI: `10.1029/2005RG000183` | Terrain slope penalty and local gradient constraints (`road`: `30°`, `rail`: `2°`) |
| **World Database on Protected Areas (WDPA)** | `WCMC/WDPA/current/polygons` | Vector polygons filtered to `PARENT_ISO == 'IND'` | UNEP-WCMC & IUCN Protected Planet (WDPA) | High-cost/barrier layer (`scripts/cost_surface.py`) and protected-area crossing impact (`scripts/impact.py`) |
| **JRC Global Surface Water (v1.4)** | `JRC/GSW1_4/GlobalSurfaceWater` | `30 m`; `occurrence` band (`>= 20%` penalized) | Pekel, J.-F., Cottam, A., Gorelick, N., & Belward, A. S. (2016). High-resolution mapping of global surface water and its long-term changes. *Nature*, 540, 418–422. DOI: `10.1038/nature20584` | River and surface-water crossing cost barrier (`scripts/cost_surface.py`, `scripts/metrics_hansen.py`) |
| **RESOLVE Ecoregions 2017** | `RESOLVE/ECOREGIONS/2017` | Vector polygons (`846` global terrestrial ecoregions) | Dinerstein, E., Olson, D., Joshi, A., et al. (2017). An Ecoregion-Based Approach to Protecting Half the Terrestrial Realm. *BioScience*. DOI: `10.1093/biosci/bix014` | Wildlife/ecoregion crossing indicators and priority conservation cost layers (`scripts/impact.py`, `scripts/cost_surface.py`) |
| **FAO GAUL (2025)** | `FAO/GAUL/2025/level1`, `FAO/GAUL/2025/level2` | Vector administrative units (`GAUL0_NAME == 'India'`) | Food and Agriculture Organization of the United Nations (FAO), Global Administrative Unit Layers | State (`level1`) and district (`level2`, proxy for cities per `decisions.md` D1) boundaries (`webmap/backend/main.py`) |

---

## 3. Legal, Policy & Sustainability Framework

1. **Forest (Conservation) Amendment Act, 2023 (India)**  
   Parliament of India. *The Forest (Conservation) Amendment Act, 2023* (Act No. 15 of 2023, renaming the *Forest (Conservation) Act, 1980* as *Van (Sanrakshan Evam Samvardhan) Adhiniyam*; assented August 4, 2023; notified into force December 1, 2023).  
   - **Relevance:** Establishes the statutory context for forest land diversion, exemptions, and linear infrastructure clearance screening in India. Consistent with `AGENTS.md` and [`boundary_source.md`](boundary_source.md), ForestWatch distinguishes `approved_boundary` from `buffer_fallback` inputs and frames all compliance flags strictly as geospatial evidence for field and regulatory review—not legal determinations.

2. **United Nations Sustainable Development Goals (SDG 15 — Life on Land)**  
   United Nations General Assembly, *Transforming our world: the 2030 Agenda for Sustainable Development* — specifically **SDG 15** targets **15.1** (terrestrial ecosystems), **15.2** (sustainable forest management and halting deforestation), **15.5** (halting biodiversity loss and habitat degradation), and **15.9** (integrating ecosystem and biodiversity values into national and local planning).

