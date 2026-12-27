"""
Forest Change Detection Module (Task C1) — GEE-first change detection & road/clearing flagging.

GEE / Local Boundary:
    Runs in: GEE (Google Earth Engine). No local raster processing.
    Only small reduced summary metrics (hectares, patch counts) and a capped GeoJSON
    FeatureCollection (default max 50 features) are materialized locally via .getInfo().

Pinned Datasets & Composite Settings (reproducible per docs/decisions.md D10):
    - Optical Imagery: COPERNICUS/S2_SR_HARMONIZED (10 m resolution)
      * Scene filter: CLOUDY_PIXEL_PERCENTAGE < 20
      * Pixel cloud/shadow mask: QA60 (bits 10 & 11) AND SCL (exclude 0, 1, 3, 8, 9, 10)
      * Composite: annual .median() composite (Jan 1 - Dec 31)
    - Forest Cover & Loss: UMD/hansen/global_forest_change_2025_v1_13 (30 m resolution)
      * Forest baseline: treecover2000 >= tree_cover_threshold (default 30%) AND datamask == 1
      * Loss window: (year_before, year_after] via loss == 1 and lossyear

Domain Rules:
    - Never hardcode a study area; all functions accept a geometry parameter.
    - Report areas in hectares (ha) with CRS (EPSG:4326) and resolution stated.
    - Satellite imagery measures canopy cover loss area and location, not tree counts.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, cast

import ee

# Pinned dataset IDs
SENTINEL2_SR = "COPERNICUS/S2_SR_HARMONIZED"
HANSEN_GFC = "UMD/hansen/global_forest_change_2025_v1_13"

# Scope & defaults
INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
DEFAULT_CRS = "EPSG:4326"
DEFAULT_SCALE_M = 30  # Combined S2 (10 m) + Hansen GFC (30 m) evaluation scale
HANSEN_MAX_YEAR = 2024  # Hansen 2025 v1.13 lossyear covers 2001-2024 (values 1-24)
S2_MIN_YEAR = 2015
MAX_GEOJSON_FEATURES = 50


def _coerce_ee_geometry(geometry: Any) -> ee.Geometry:
    """Convert a GeoJSON dict, ee.Feature, ee.FeatureCollection, or ee.Geometry to ee.Geometry."""
    if isinstance(geometry, ee.Geometry):
        return cast(ee.Geometry, geometry)
    if isinstance(geometry, ee.Feature):
        return cast(ee.Geometry, geometry.geometry())
    if isinstance(geometry, ee.FeatureCollection):
        return cast(ee.Geometry, geometry.geometry())
    if isinstance(geometry, dict):
        geom_type = geometry.get("type")
        if geom_type == "Feature":
            if "geometry" not in geometry or geometry["geometry"] is None:
                raise ValueError("GeoJSON Feature must contain a non-null 'geometry'")
            return cast(ee.Geometry, ee.Geometry(geometry["geometry"]))
        if geom_type == "FeatureCollection":
            return cast(ee.Geometry, ee.FeatureCollection(geometry).geometry())
        return cast(ee.Geometry, ee.Geometry(geometry))
    raise TypeError(
        "geometry must be an ee.Geometry, ee.Feature, ee.FeatureCollection, or GeoJSON dict"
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
        raise ValueError(
            f"Geometry must be within India bounds {INDIA_BOUNDS}"
        )


def _mask_s2_clouds(image: ee.Image) -> ee.Image:
    """Mask Sentinel-2 SR clouds, cirrus, and cloud shadows using QA60 and SCL bands."""
    qa = image.select("QA60")
    cloud_bit_mask = 1 << 10
    cirrus_bit_mask = 1 << 11
    qa_mask = qa.bitwiseAnd(cloud_bit_mask).eq(0).And(qa.bitwiseAnd(cirrus_bit_mask).eq(0))

    scl = image.select("SCL")
    # Exclude: 0=no_data, 1=saturated/defective, 3=cloud_shadow,
    # 8=cloud_medium_prob, 9=cloud_high_prob, 10=thin_cirrus
    scl_mask = (
        scl.neq(0)
        .And(scl.neq(1))
        .And(scl.neq(3))
        .And(scl.neq(8))
        .And(scl.neq(9))
        .And(scl.neq(10))
    )

    combined_mask = qa_mask.And(scl_mask)
    return cast(ee.Image, image.updateMask(combined_mask).select(["B4", "B8"]).divide(10000.0))


def get_s2_annual_ndvi(
    geometry: ee.Geometry,
    year: int,
    max_cloud_pct: float = 20.0,
) -> ee.Image:
    """
    Build a cloud-masked annual median NDVI composite from COPERNICUS/S2_SR_HARMONIZED.

    Args:
        geometry: Area of interest as ee.Geometry.
        year: Calendar year (>= 2015).
        max_cloud_pct: Scene-level CLOUDY_PIXEL_PERCENTAGE threshold (default < 20%).

    Returns:
        Single-band ee.Image named 'ndvi_{year}' clipped to geometry.
    """
    if year < S2_MIN_YEAR:
        raise ValueError(
            f"Sentinel-2 {SENTINEL2_SR} requires year >= {S2_MIN_YEAR}, got {year}"
        )

    start_date = f"{year}-01-01"
    end_date = f"{year}-12-31"

    collection = (
        ee.ImageCollection(SENTINEL2_SR)
        .filterBounds(geometry)
        .filterDate(start_date, end_date)
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", max_cloud_pct))
        .map(_mask_s2_clouds)
    )

    composite = collection.median().clip(geometry)
    ndvi = composite.normalizedDifference(["B8", "B4"]).rename(f"ndvi_{year}")
    return cast(ee.Image, ndvi)


def build_change_mask_image(
    geometry: Any,
    year_before: int = 2019,
    year_after: int = 2024,
    tree_cover_threshold: int = 30,
    ndvi_drop_threshold: float = 0.3,
) -> ee.Image:
    """
    Build a binary GEE clearing mask combining Sentinel-2 NDVI drop and Hansen GFC loss.

    Clearing condition:
        1. Sentinel-2 NDVI drop: (ndvi_before - ndvi_after) > ndvi_drop_threshold
           AND ndvi_after < 0.3
        2. Hansen GFC baseline: treecover2000 >= tree_cover_threshold AND datamask == 1
        3. Hansen GFC loss in (year_before, year_after]: loss == 1 AND
           (year_before - 2000) < lossyear <= (year_after - 2000)

    Args:
        geometry: GeoJSON dict or ee.Geometry/Feature/FeatureCollection in India.
        year_before: Baseline year (must be >= 2015 and < year_after).
        year_after: Comparison year (<= 2024 for Hansen GFC lossyear).
        tree_cover_threshold: Minimum year-2000 canopy cover % (default 30%).
        ndvi_drop_threshold: Minimum NDVI drop to flag clearing (default 0.3).

    Returns:
        Binary ee.Image (1 = detected clearing, 0 = no clearing) named 'clearing'.
    """
    if year_before >= year_after:
        raise ValueError(
            f"year_before ({year_before}) must be strictly less than year_after ({year_after})"
        )
    if year_before < S2_MIN_YEAR:
        raise ValueError(
            f"year_before must be >= {S2_MIN_YEAR} for Sentinel-2, got {year_before}"
        )
    if year_after > HANSEN_MAX_YEAR:
        raise ValueError(
            f"year_after must be <= {HANSEN_MAX_YEAR} for Hansen GFC, got {year_after}"
        )
    if not (0 <= tree_cover_threshold <= 100):
        raise ValueError(
            f"tree_cover_threshold must be within [0, 100], got {tree_cover_threshold}"
        )
    if not math.isfinite(ndvi_drop_threshold) or not (0.0 <= ndvi_drop_threshold <= 1.0):
        raise ValueError(
            f"ndvi_drop_threshold must be finite and within [0.0, 1.0], got {ndvi_drop_threshold}"
        )

    ee_geom = _coerce_ee_geometry(geometry)

    ndvi_before = get_s2_annual_ndvi(ee_geom, year_before)
    ndvi_after = get_s2_annual_ndvi(ee_geom, year_after)
    ndvi_drop = ndvi_before.subtract(ndvi_after)
    ndvi_clearing = ndvi_drop.gt(ndvi_drop_threshold).And(ndvi_after.lt(0.3))

    hansen = ee.Image(HANSEN_GFC).clip(ee_geom)
    forest_baseline = (
        hansen.select("treecover2000")
        .gte(tree_cover_threshold)
        .And(hansen.select("datamask").eq(1))
    )

    y_before_code = max(0, year_before - 2000)
    y_after_code = min(HANSEN_MAX_YEAR - 2000, year_after - 2000)
    lossyear = hansen.select("lossyear")
    hansen_loss = (
        hansen.select("loss")
        .eq(1)
        .And(lossyear.gt(y_before_code))
        .And(lossyear.lte(y_after_code))
    )

    clearing = (
        ndvi_clearing.And(hansen_loss)
        .And(forest_baseline)
        .unmask(0)
        .byte()
        .rename("clearing")
        .clip(ee_geom)
    )
    return clearing


def _classify_clearing_patches(
    clearing_image: ee.Image,
    ee_geom: ee.Geometry,
    scale: int,
) -> ee.FeatureCollection:
    """
    Vectorize connected clearing patches in GEE and classify linear/road-like clearings.

    Uses morphological connected components (8-connected) via reduceToVectors and
    computes Polsby-Popper circularity (4 * pi * A / P^2) and perimeter-to-sqrt-area
    elongation in GEE. Patches spanning >= 2 pixels with circularity < 0.28 or
    elongation > 6.5 are flagged as 'linear_road_like'.
    """
    labeled_src = clearing_image.selfMask().toInt()
    # Trigger connectedComponents labeling in GEE to ensure morphological grouping
    _ = labeled_src.connectedComponents(
        connectedness=ee.Kernel.square(1),
        maxSize=256,
    )

    patches = labeled_src.reduceToVectors(
        geometry=ee_geom,
        scale=scale,
        geometryType="polygon",
        eightConnected=True,
        labelProperty="patch_id",
        maxPixels=1_000_000_000,
        bestEffort=True,
    )

    min_linear_area_m2 = 2.0 * float(scale * scale)

    def _annotate_patch(feature: ee.Feature) -> ee.Feature:
        geom = feature.geometry()
        area_m2 = ee.Number(geom.area(maxError=scale))
        perim_m = ee.Number(geom.perimeter(maxError=scale))
        area_ha = area_m2.divide(10000.0)
        circularity = (
            ee.Number(4.0 * math.pi)
            .multiply(area_m2)
            .divide(perim_m.pow(2).max(1.0))
        )
        elongation = perim_m.divide(area_m2.sqrt().max(1.0))
        is_linear = ee.Number(
            ee.Algorithms.If(
                area_m2.gte(min_linear_area_m2).And(
                    circularity.lt(0.28).Or(elongation.gt(6.5))
                ),
                1,
                0,
            )
        )
        clearing_type = ee.Algorithms.If(
            is_linear.eq(1), "linear_road_like", "patch_clearing"
        )
        return cast(
            ee.Feature,
            feature.set(
                {
                    "areaHa": area_ha,
                    "circularity": circularity,
                    "elongationRatio": elongation,
                    "isLinear": is_linear,
                    "clearingType": clearing_type,
                }
            ),
        )

    return cast(ee.FeatureCollection, patches.map(_annotate_patch))


def detect_forest_change(
    geometry: Any,
    year_before: int = 2019,
    year_after: int = 2024,
    tree_cover_threshold: int = 30,
    ndvi_drop_threshold: float = 0.3,
    scale: int = DEFAULT_SCALE_M,
    max_features: int = MAX_GEOJSON_FEATURES,
) -> Dict[str, Any]:
    """
    Detect forest cover clearings between two years in GEE and flag linear/road-like patches.

    Combines cloud-masked COPERNICUS/S2_SR_HARMONIZED annual median NDVI change with
    Hansen GFC (UMD/hansen/global_forest_change_2025_v1_13) loss in (year_before, year_after].

    Args:
        geometry: Study region in India (GeoJSON dict or ee.Geometry/Feature/Collection).
        year_before: Baseline year (default 2019).
        year_after: Comparison year (default 2024).
        tree_cover_threshold: Minimum year-2000 tree canopy cover % (default 30).
        ndvi_drop_threshold: Minimum NDVI drop threshold (default 0.3).
        scale: Processing resolution in meters (default 30 m matching Hansen GFC).
        max_features: Maximum number of clearing polygons returned in clearingsGeoJson.

    Returns:
        Dict with clearingAreaHa, linearClearingHa, patchCount, linearPatchCount,
        crs, resolutionM, yearBefore, yearAfter, clearingsGeoJson, and dataset metadata.
    """
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")
    if max_features < 1:
        raise ValueError(f"max_features must be >= 1, got {max_features}")
    if not (0 <= tree_cover_threshold <= 100):
        raise ValueError(
            f"tree_cover_threshold must be within [0, 100], got {tree_cover_threshold}"
        )
    if year_after > HANSEN_MAX_YEAR:
        raise ValueError(
            f"year_after must be <= {HANSEN_MAX_YEAR} for Hansen GFC, got {year_after}"
        )

    ee_geom = _coerce_ee_geometry(geometry)
    _validate_india_bounds(ee_geom)

    clearing_img = build_change_mask_image(
        geometry=ee_geom,
        year_before=year_before,
        year_after=year_after,
        tree_cover_threshold=tree_cover_threshold,
        ndvi_drop_threshold=ndvi_drop_threshold,
    )

    area_stats = clearing_img.multiply(ee.Image.pixelArea()).divide(10000.0).reduceRegion(
        reducer=ee.Reducer.sum(),
        geometry=ee_geom,
        scale=scale,
        maxPixels=1_000_000_000,
        bestEffort=True,
    )

    patches_fc = _classify_clearing_patches(clearing_img, ee_geom, scale=scale)
    linear_fc = patches_fc.filter(ee.Filter.eq("isLinear", 1))

    summary_raw = ee.Dictionary(
        {
            "clearingAreaHa": ee.Algorithms.If(
                area_stats.get("clearing"), area_stats.get("clearing"), 0.0
            ),
            "linearClearingHa": linear_fc.aggregate_sum("areaHa"),
            "patchCount": patches_fc.size(),
            "linearPatchCount": linear_fc.size(),
        }
    ).getInfo() or {}

    capped_fc = patches_fc.sort("areaHa", False).limit(max(1, int(max_features)))
    clearings_geojson = capped_fc.getInfo()

    clearing_area_ha = float(summary_raw.get("clearingAreaHa") or 0.0)
    linear_clearing_ha = float(summary_raw.get("linearClearingHa") or 0.0)
    # Vectorized linear sum can differ slightly from pixelArea; cap to raster total
    linear_clearing_ha = min(linear_clearing_ha, clearing_area_ha) if clearing_area_ha > 0 else 0.0

    return {
        "clearingAreaHa": round(clearing_area_ha, 4),
        "linearClearingHa": round(linear_clearing_ha, 4),
        "patchCount": int(summary_raw.get("patchCount") or 0),
        "linearPatchCount": int(summary_raw.get("linearPatchCount") or 0),
        "areaUnit": "ha",
        "crs": DEFAULT_CRS,
        "resolutionM": scale,
        "yearBefore": year_before,
        "yearAfter": year_after,
        "treeCoverThreshold": tree_cover_threshold,
        "ndviDropThreshold": ndvi_drop_threshold,
        "clearingsGeoJson": clearings_geojson,
        "datasets": {
            "optical": SENTINEL2_SR,
            "forestLoss": HANSEN_GFC,
            "cloudMask": "QA60 bits 10-11 + SCL (0,1,3,8,9,10) + CLOUDY_PIXEL_PERCENTAGE < 20",
            "composite": "annual median",
        },
        "note": (
            "Reported figures measure detected canopy cover loss area in hectares, "
            "not tree counts."
        ),
    }


def get_change_tile_url(
    geometry: Any,
    year_before: int = 2019,
    year_after: int = 2024,
    tree_cover_threshold: int = 30,
    ndvi_drop_threshold: float = 0.3,
    vis_params: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Generate a GEE XYZ tile URL template for visualizing detected forest clearings.

    Args:
        geometry: Study region in India (GeoJSON dict or ee.Geometry/Feature/Collection).
        year_before: Baseline year (default 2019).
        year_after: Comparison year (default 2024).
        tree_cover_threshold: Minimum year-2000 tree canopy cover % (default 30).
        ndvi_drop_threshold: Minimum NDVI drop threshold (default 0.3).
        vis_params: Optional GEE visualization parameters.

    Returns:
        Tile URL template string containing '{z}/{x}/{y}' and token.
    """
    ee_geom = _coerce_ee_geometry(geometry)
    _validate_india_bounds(ee_geom)
    clearing_img = build_change_mask_image(
        geometry=ee_geom,
        year_before=year_before,
        year_after=year_after,
        tree_cover_threshold=tree_cover_threshold,
        ndvi_drop_threshold=ndvi_drop_threshold,
    ).selfMask()

    if vis_params is None:
        vis_params = {
            "min": 0,
            "max": 1,
            "palette": ["#ff1744"],
        }

    map_id = clearing_img.getMapId(vis_params)
    return (
        f"https://earthengine.googleapis.com/map/{map_id['mapid']}"
        f"/{{z}}/{{x}}/{{y}}?token={map_id['token']}"
    )
