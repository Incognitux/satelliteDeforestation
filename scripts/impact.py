"""
Ecological Impact & Fragmentation Module (Task C3) — GEE-first impact assessment.

GEE / Local Boundary:
    Runs in: GEE (Google Earth Engine). No local raster processing.
    Forest area loss, connectedComponents fragmentation statistics, WDPA protected-area
    intersections, and RESOLVE ecoregion crossings are all computed on GEE servers.
    Only small reduced numeric summaries and unique protected-area/ecoregion name lists
    are materialized locally via .getInfo(). Composite risk scoring (0-100) runs locally
    on those small scalar indicators.

Pinned Datasets (reproducible per docs/decisions.md D10):
    - Forest Cover & Loss: UMD/hansen/global_forest_change_2025_v1_13 (30 m resolution)
    - Protected Areas: WCMC/WDPA/current/polygons (filtered to PARENT_ISO == 'IND')
    - Ecoregions / Corridors: RESOLVE/ECOREGIONS/2017

Domain Rules:
    - Never hardcode a study area; all functions accept geometry / route_coords.
    - Areas are reported in hectares (ha) with CRS (EPSG:4326) and resolution stated.
    - Never word outputs as tree counts.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple, cast

import ee

# Pinned dataset IDs
HANSEN_GFC = "UMD/hansen/global_forest_change_2025_v1_13"
WDPA_DATASET = "WCMC/WDPA/current/polygons"
ECOREGIONS_DATASET = "RESOLVE/ECOREGIONS/2017"

# Scope & defaults
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
DEFAULT_CRS = "EPSG:4326"
DEFAULT_SCALE_M = 30
HANSEN_MIN_YEAR = 2000
HANSEN_MAX_YEAR = 2024
GAIN_APPLICATION_START_YEAR = 2012  # Hansen cumulative gain is not annual; apply only from 2012+
MAX_CORRIDOR_WIDTH_M = 50000.0


def _coerce_ee_geometry(geometry: Any) -> ee.Geometry:
    """Convert GeoJSON dict, ee.Feature, ee.FeatureCollection, or ee.Geometry to ee.Geometry."""
    if isinstance(geometry, ee.Geometry):
        return cast(ee.Geometry, geometry)
    if isinstance(geometry, ee.Feature):
        return cast(ee.Geometry, geometry.geometry())
    if isinstance(geometry, ee.FeatureCollection):
        return cast(ee.Geometry, geometry.geometry())
    if isinstance(geometry, dict):
        geom_type = geometry.get("type")
        if geom_type == "Feature":
            if not geometry.get("geometry"):
                raise ValueError("GeoJSON Feature must contain a non-null 'geometry'")
            return cast(ee.Geometry, ee.Geometry(geometry["geometry"]))
        if geom_type == "FeatureCollection":
            return cast(ee.Geometry, ee.FeatureCollection(geometry).geometry())
        return cast(ee.Geometry, ee.Geometry(geometry))
    raise TypeError(
        "aoi_geometry must be an ee.Geometry, ee.Feature, ee.FeatureCollection, or GeoJSON dict"
    )


def _validate_india_bounds(ee_geom: ee.Geometry) -> None:
    """Ensure geometry bounding box falls within India scope [68, 6, 98, 38]."""
    bounds = ee_geom.bounds().getInfo() or {}
    coords = bounds.get("coordinates", [[]])[0]
    if not coords:
        raise ValueError(f"Unable to validate geometry bounds within India scope {INDIA_BOUNDS}")
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    if (
        not all(math.isfinite(v) for v in lons + lats)
        or min(lons) < INDIA_BOUNDS[0]
        or max(lons) > INDIA_BOUNDS[2]
        or min(lats) < INDIA_BOUNDS[1]
        or max(lats) > INDIA_BOUNDS[3]
    ):
        raise ValueError(f"Geometry must be within India bounds {INDIA_BOUNDS}")


def _validate_route_coords_in_india(route_coords: List[List[float]]) -> List[List[float]]:
    """Validate route_coords has >= 2 finite [lon, lat] pairs inside India bounds."""
    if len(route_coords) < 2:
        raise ValueError("route_coords must contain at least 2 [lon, lat] points")
    cleaned: List[List[float]] = []
    for idx, pt in enumerate(route_coords):
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError(f"route_coords[{idx}] must be a 2-element [lon, lat] pair")
        if isinstance(pt[0], bool) or isinstance(pt[1], bool):
            raise ValueError(f"route_coords[{idx}] coordinates must be numeric")
        try:
            lon = float(pt[0])
            lat = float(pt[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"route_coords[{idx}] coordinates must be numeric") from exc
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError(f"route_coords[{idx}] coordinates must be finite numbers")
        if (
            lon < INDIA_BOUNDS[0]
            or lon > INDIA_BOUNDS[2]
            or lat < INDIA_BOUNDS[1]
            or lat > INDIA_BOUNDS[3]
        ):
            raise ValueError(f"route_coords[{idx}] must be within India bounds {INDIA_BOUNDS}")
        cleaned.append([lon, lat])
    return cleaned


def _build_forest_mask(
    hansen: ee.Image,
    year: int,
    tree_cover_threshold: int,
    region: ee.Geometry,
) -> ee.Image:
    """Build binary Hansen GFC forest mask for a given year (2000-2024).

    Applies cumulative `gain` when `year >= GAIN_APPLICATION_START_YEAR` (2012),
    matching `scripts/metrics_hansen.py:get_forest_mask_year`.
    """
    forest_2000 = (
        hansen.select("treecover2000")
        .gte(tree_cover_threshold)
        .And(hansen.select("datamask").eq(1))
    )
    if year == 2000:
        return cast(ee.Image, forest_2000.rename("forest").clip(region))

    lossyear = hansen.select("lossyear")
    loss_up_to = (
        hansen.select("loss")
        .eq(1)
        .And(lossyear.gt(0))
        .And(lossyear.lte(year - 2000))
    )
    forest = forest_2000.And(loss_up_to.Not())
    if year >= GAIN_APPLICATION_START_YEAR:
        forest = forest.Or(hansen.select("gain"))
    return cast(ee.Image, forest.rename("forest").clip(region))


def _gee_patch_stats(
    forest_mask: ee.Image,
    region: ee.Geometry,
    scale: int,
) -> ee.Dictionary:
    """Compute forest area (ha) and connectedComponents patch stats in GEE."""
    pixel_ha = ee.Image.pixelArea().divide(10000.0)
    forest_area_stats = (
        forest_mask.rename("forest")
        .multiply(pixel_ha)
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=region,
            scale=scale,
            maxPixels=1_000_000_000,
            bestEffort=True,
        )
    )

    cc = forest_mask.selfMask().connectedComponents(
        connectedness=ee.Kernel.square(1),
        maxSize=256,
    )
    labels = cc.select("labels")

    patch_count_stats = labels.reduceRegion(
        reducer=ee.Reducer.countDistinctNonNull(),
        geometry=region,
        scale=scale,
        maxPixels=1_000_000_000,
        bestEffort=True,
    )
    labeled_area_stats = (
        labels.gte(0)
        .multiply(pixel_ha)
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=region,
            scale=scale,
            maxPixels=1_000_000_000,
            bestEffort=True,
        )
    )

    forest_val = forest_area_stats.get("forest")
    patch_val = patch_count_stats.get("labels")
    labeled_val = labeled_area_stats.get("labels")

    return ee.Dictionary(
        {
            "forestHa": ee.Algorithms.If(forest_val, forest_val, 0.0),
            "patchCount": ee.Algorithms.If(patch_val, patch_val, 0),
            "labeledAreaHa": ee.Algorithms.If(labeled_val, labeled_val, 0.0),
        }
    )


def _resolve_patch_metrics(raw: Dict[str, Any]) -> Tuple[float, int, float]:
    """Convert raw GEE patch dict to (forest_ha, patch_count, mean_patch_size_ha)."""
    forest_ha = float(raw.get("forestHa") or 0.0)
    patch_count = int(raw.get("patchCount") or 0)
    labeled_ha = float(raw.get("labeledAreaHa") or 0.0)

    if forest_ha <= 0.0:
        return 0.0, 0, 0.0

    # If contiguous forest exceeded connectedComponents maxSize=256, treat as 1 large patch
    if patch_count == 0:
        return forest_ha, 1, forest_ha

    area_for_mean = labeled_ha if labeled_ha > 0.0 else forest_ha
    return forest_ha, patch_count, area_for_mean / patch_count


def _compute_ecological_risk_score(
    forest_before_ha: float,
    forest_lost_ha: float,
    patches_created: int,
    mean_patch_before_ha: float,
    mean_patch_delta_ha: float,
    protected_areas_count: int,
    protected_overlap_ha: float,
    ecoregions_count: int,
) -> Tuple[float, str, Dict[str, float]]:
    """
    Compute composite ecological risk score (0-100) and riskLevel.

    Weights:
        - Forest cover loss (0-35): relative % loss + absolute hectares lost
        - Fragmentation change (0-25): new patches created + mean patch shrinkage
        - Protected area crossings (0-30): WDPA polygons intersected + overlap area (ha)
        - Ecoregion diversity (0-10): distinct RESOLVE ecoregions crossed
    """
    loss_pct = (forest_lost_ha / forest_before_ha * 100.0) if forest_before_ha > 0 else 0.0
    loss_score = min(35.0, (loss_pct * 1.5) + min(15.0, forest_lost_ha * 0.15))

    new_patch_score = min(15.0, max(0, patches_created) * 1.5)
    if mean_patch_before_ha > 0 and mean_patch_delta_ha < 0:
        shrink_ratio = abs(mean_patch_delta_ha) / mean_patch_before_ha
        shrink_score = min(10.0, shrink_ratio * 20.0)
    else:
        shrink_score = 0.0
    frag_score = min(25.0, new_patch_score + shrink_score)

    pa_score = min(
        30.0,
        min(20.0, protected_areas_count * 10.0) + min(10.0, protected_overlap_ha * 0.1),
    )
    eco_score = min(10.0, ecoregions_count * 3.5)

    total_score = round(min(100.0, max(0.0, loss_score + frag_score + pa_score + eco_score)), 2)

    if total_score < 25.0:
        risk_level = "low"
    elif total_score < 50.0:
        risk_level = "moderate"
    elif total_score < 75.0:
        risk_level = "high"
    else:
        risk_level = "critical"

    breakdown = {
        "forestLossScore": round(loss_score, 2),
        "fragmentationScore": round(frag_score, 2),
        "protectedAreaScore": round(pa_score, 2),
        "ecoregionScore": round(eco_score, 2),
    }
    return total_score, risk_level, breakdown


def assess_ecological_impact(
    aoi_geometry: Optional[Any],
    year_before: int = 2019,
    year_after: int = 2024,
    route_coords: Optional[List[List[float]]] = None,
    corridor_width_m: float = 1000.0,
    tree_cover_threshold: int = 30,
    scale: int = DEFAULT_SCALE_M,
) -> Dict[str, Any]:
    """
    Assess forest loss, landscape fragmentation, and protected-area/ecoregion crossings in GEE.

    Args:
        aoi_geometry: Study region in India (GeoJSON dict or ee.Geometry/Feature/Collection).
            May be None if `route_coords` is provided (defaults to buffered route corridor).
        year_before: Baseline year in [2000, 2024] (default 2019).
        year_after: Comparison year in [2000, 2024] strictly > year_before (default 2024).
        route_coords: Optional list of [lon, lat] coordinates defining an alignment.
        corridor_width_m: Buffer width in meters around route_coords (default 1000.0 m).
        tree_cover_threshold: Minimum year-2000 tree canopy cover % (default 30).
        scale: Processing resolution in meters (default 30 m Hansen native).

    Returns:
        Dict with forestAreaLostHa, fragmentation metrics (patchesBefore, patchesAfter,
        patchesCreated, meanPatchSizeBeforeHa, meanPatchSizeAfterHa, meanPatchSizeDeltaHa),
        protectedAreasCrossed, ecoregionsCrossed, protectedOverlapHa,
        ecologicalRiskScore, riskLevel, crs, and resolutionM.
    """
    if year_before < HANSEN_MIN_YEAR or year_after > HANSEN_MAX_YEAR:
        raise ValueError(
            f"Years must be within [{HANSEN_MIN_YEAR}, {HANSEN_MAX_YEAR}], "
            f"got year_before={year_before}, year_after={year_after}"
        )
    if year_before >= year_after:
        raise ValueError(
            f"year_before ({year_before}) must be strictly less than year_after ({year_after})"
        )
    if (
        not math.isfinite(corridor_width_m)
        or corridor_width_m <= 0
        or corridor_width_m > MAX_CORRIDOR_WIDTH_M
    ):
        raise ValueError(
            f"corridor_width_m must be finite and within (0, {MAX_CORRIDOR_WIDTH_M}], "
            f"got {corridor_width_m}"
        )
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    if not (0 <= tree_cover_threshold <= 100):
        raise ValueError(
            f"tree_cover_threshold must be within [0, 100], got {tree_cover_threshold}"
        )

    corridor_geom: Optional[ee.Geometry] = None
    if route_coords is not None:
        validated_coords = _validate_route_coords_in_india(route_coords)
        corridor_geom = ee.Geometry.LineString(validated_coords).buffer(float(corridor_width_m))

    if aoi_geometry is not None:
        analysis_geom = _coerce_ee_geometry(aoi_geometry)
    elif corridor_geom is not None:
        analysis_geom = corridor_geom
    else:
        raise ValueError("Either aoi_geometry or route_coords must be provided")

    _validate_india_bounds(analysis_geom)
    crossing_geom = corridor_geom if corridor_geom is not None else analysis_geom

    hansen = ee.Image(HANSEN_GFC).clip(analysis_geom)
    forest_before = _build_forest_mask(
        hansen, year_before, tree_cover_threshold, analysis_geom
    )
    forest_after = _build_forest_mask(
        hansen, year_after, tree_cover_threshold, analysis_geom
    )

    loss_between = forest_before.And(forest_after.Not()).rename("loss_between")
    loss_area_stats = (
        loss_between.multiply(ee.Image.pixelArea())
        .divide(10000.0)
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=analysis_geom,
            scale=scale,
            maxPixels=1_000_000_000,
            bestEffort=True,
        )
    )

    before_stats_ee = _gee_patch_stats(forest_before, analysis_geom, scale)
    after_stats_ee = _gee_patch_stats(forest_after, analysis_geom, scale)

    # Protected Areas (WDPA filtered to India) & RESOLVE Ecoregions
    wdpa = (
        ee.FeatureCollection(WDPA_DATASET)
        .filter(ee.Filter.eq("PARENT_ISO", "IND"))
        .filterBounds(crossing_geom)
    )
    wdpa_mask = ee.Image.constant(0).byte().paint(wdpa, 1)
    protected_overlap_stats = (
        wdpa_mask.multiply(ee.Image.pixelArea())
        .divide(10000.0)
        .reduceRegion(
            reducer=ee.Reducer.sum(),
            geometry=crossing_geom,
            scale=scale,
            maxPixels=1_000_000_000,
            bestEffort=True,
        )
    )
    pa_names_ee = wdpa.aggregate_array("NAME")

    ecoregions = ee.FeatureCollection(ECOREGIONS_DATASET).filterBounds(crossing_geom)
    eco_names_ee = ecoregions.aggregate_array("ECO_NAME")

    payload = ee.Dictionary(
        {
            "forestAreaLostHa": ee.Algorithms.If(
                loss_area_stats.get("loss_between"),
                loss_area_stats.get("loss_between"),
                0.0,
            ),
            "before": before_stats_ee,
            "after": after_stats_ee,
            "protectedOverlapHa": ee.Algorithms.If(
                protected_overlap_stats.get("constant"),
                protected_overlap_stats.get("constant"),
                0.0,
            ),
            "protectedNames": pa_names_ee,
            "ecoregionNames": eco_names_ee,
        }
    ).getInfo() or {}

    forest_lost_ha = float(payload.get("forestAreaLostHa") or 0.0)
    forest_before_ha, patches_before, mean_before_ha = _resolve_patch_metrics(
        payload.get("before") or {}
    )
    forest_after_ha, patches_after, mean_after_ha = _resolve_patch_metrics(
        payload.get("after") or {}
    )

    patches_created = patches_after - patches_before
    mean_delta_ha = mean_after_ha - mean_before_ha

    protected_areas_crossed = sorted(
        {str(name) for name in (payload.get("protectedNames") or []) if name}
    )
    ecoregions_crossed = sorted(
        {str(name) for name in (payload.get("ecoregionNames") or []) if name}
    )
    protected_overlap_ha = float(payload.get("protectedOverlapHa") or 0.0)

    risk_score, risk_level, risk_breakdown = _compute_ecological_risk_score(
        forest_before_ha=forest_before_ha,
        forest_lost_ha=forest_lost_ha,
        patches_created=patches_created,
        mean_patch_before_ha=mean_before_ha,
        mean_patch_delta_ha=mean_delta_ha,
        protected_areas_count=len(protected_areas_crossed),
        protected_overlap_ha=protected_overlap_ha,
        ecoregions_count=len(ecoregions_crossed),
    )

    return {
        "forestBeforeHa": round(forest_before_ha, 4),
        "forestAfterHa": round(forest_after_ha, 4),
        "forestAreaLostHa": round(forest_lost_ha, 4),
        "patchesBefore": patches_before,
        "patchesAfter": patches_after,
        "patchesCreated": patches_created,
        "meanPatchSizeBeforeHa": round(mean_before_ha, 4),
        "meanPatchSizeAfterHa": round(mean_after_ha, 4),
        "meanPatchSizeDeltaHa": round(mean_delta_ha, 4),
        "protectedAreasCrossed": protected_areas_crossed,
        "ecoregionsCrossed": ecoregions_crossed,
        "protectedOverlapHa": round(protected_overlap_ha, 4),
        "ecologicalRiskScore": risk_score,
        "riskLevel": risk_level,
        "riskBreakdown": risk_breakdown,
        "areaUnit": "ha",
        "crs": DEFAULT_CRS,
        "resolutionM": scale,
        "yearBefore": year_before,
        "yearAfter": year_after,
        "treeCoverThreshold": tree_cover_threshold,
        "datasets": {
            "forestCover": HANSEN_GFC,
            "protectedAreas": WDPA_DATASET,
            "ecoregions": ECOREGIONS_DATASET,
        },
        "note": (
            "Reported figures measure canopy cover area in hectares and landscape "
            "fragmentation at 30 m resolution, not tree counts."
        ),
    }
