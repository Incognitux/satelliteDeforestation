"""
Boundary Compliance Screening Module (Task C2) — GEE-first clearing vs. boundary comparison.

GEE / Local Boundary:
    Runs in: GEE (Google Earth Engine). No local raster processing.
    All spatial intersections, boundary buffering, and pixel-area summations execute on
    GEE servers; only small scalar hectare totals are returned locally via .getInfo().

Domain & Policy Rules (AGENTS.md & docs/boundary_source.md M4):
    - Primary Mode ("approved_boundary"): Used when an official project/forest-clearance
      boundary (e.g., MoEFCC PARIVESH / state forest department polygon) is provided.
    - Fallback Mode ("buffer_fallback"): Used when no official boundary is supplied;
      constructs a symmetric geodesic buffer of `buffer_width_m` (default 1000 m) around
      the alignment or AOI. Always recorded explicitly on output.
    - Compliance flags indicate spatial cover loss outside the selected boundary as
      EVIDENCE FOR FIELD/REGULATORY REVIEW ONLY — never a legal finding or statutory ruling
      (e.g., under the Forest (Conservation) Amendment Act, 2023).
    - Areas are reported in hectares (ha) with CRS (EPSG:4326) and resolution stated;
      never worded as tree counts.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, cast

import ee

INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
DEFAULT_CRS = "EPSG:4326"
DEFAULT_BUFFER_WIDTH_M = 1000.0
MAX_BUFFER_WIDTH_M = 50000.0
DEFAULT_SCALE_M = 30

REVIEW_DISCLAIMER = (
    "Flagged clearings represent satellite-detected canopy cover loss outside the "
    "evaluated boundary and serve strictly as evidence for field and regulatory review, "
    "not a legal finding or statutory compliance determination. Reported figures reflect "
    "canopy cover area in hectares, not tree counts."
)


def _coerce_ee_geometry(obj: Any, name: str = "geometry") -> ee.Geometry:
    """Convert GeoJSON dict, ee.Feature, ee.FeatureCollection, or ee.Geometry to ee.Geometry."""
    if isinstance(obj, ee.Geometry):
        return cast(ee.Geometry, obj)
    if isinstance(obj, ee.Feature):
        return cast(ee.Geometry, obj.geometry())
    if isinstance(obj, ee.FeatureCollection):
        return cast(ee.Geometry, obj.geometry())
    if isinstance(obj, dict):
        obj_type = obj.get("type")
        if obj_type == "Feature":
            if not obj.get("geometry"):
                raise ValueError(f"{name} GeoJSON Feature must contain a non-null 'geometry'")
            return cast(ee.Geometry, ee.Geometry(obj["geometry"]))
        if obj_type == "FeatureCollection":
            features = obj.get("features", [])
            if not features:
                raise ValueError(f"{name} GeoJSON FeatureCollection cannot be empty")
            return cast(ee.Geometry, ee.FeatureCollection(obj).geometry())
        return cast(ee.Geometry, ee.Geometry(obj))
    raise TypeError(
        f"{name} must be an ee.Geometry, ee.Feature, ee.FeatureCollection, or GeoJSON dict"
    )


def _is_vector_input(obj: Any) -> bool:
    """Return True when obj represents vector geometry/GeoJSON rather than an ee.Image."""
    return isinstance(obj, (ee.Geometry, ee.Feature, ee.FeatureCollection, dict))


def _validate_india_bounds(ee_geom: ee.Geometry, name: str = "geometry") -> None:
    """Ensure geometry bounding box falls within India scope [68, 6, 98, 38]."""
    bounds = ee_geom.bounds().getInfo() or {}
    coords = bounds.get("coordinates", [[]])[0]
    if not coords:
        raise ValueError(f"Unable to validate {name} bounds within India scope {INDIA_BOUNDS}")
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    if (
        not all(math.isfinite(v) for v in lons + lats)
        or min(lons) < INDIA_BOUNDS[0]
        or max(lons) > INDIA_BOUNDS[2]
        or min(lats) < INDIA_BOUNDS[1]
        or max(lats) > INDIA_BOUNDS[3]
    ):
        raise ValueError(f"{name} must be within India bounds {INDIA_BOUNDS}")


def check_boundary_compliance(
    clearings_image_or_geom: Any,
    alignment_or_aoi: Any,
    approved_boundary: Optional[Any] = None,
    buffer_width_m: float = DEFAULT_BUFFER_WIDTH_M,
    scale: int = DEFAULT_SCALE_M,
    analysis_geometry: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Compare detected clearings against an approved boundary or symmetric alignment buffer.

    Args:
        clearings_image_or_geom: Binary clearing mask (ee.Image where > 0 indicates clearing)
            or clearing polygon geometry (GeoJSON dict, ee.Geometry, ee.Feature,
            or ee.FeatureCollection).
        alignment_or_aoi: Proposed infrastructure alignment (LineString) or AOI polygon
            (GeoJSON dict or EE geometry/feature).
        approved_boundary: Optional official boundary (GeoJSON dict or EE geometry/feature).
            If provided, sets boundarySource='approved_boundary'. Otherwise constructs a
            buffer of `buffer_width_m` around `alignment_or_aoi` and sets
            boundarySource='buffer_fallback'.
        buffer_width_m: Fallback buffer width in meters when approved_boundary is None
            (default 1000.0 m per M4).
        scale: Evaluation resolution in meters for raster area reductions (default 30 m).
        analysis_geometry: Optional explicit bounding geometry for raster reductions.

    Returns:
        Dict containing boundarySource, bufferWidthM, totalClearingHa, insideBoundaryHa,
        outsideBoundaryHa, outsidePct, crs, resolutionM, complianceStatus, and disclaimer.
    """
    if not math.isfinite(buffer_width_m) or buffer_width_m <= 0 or buffer_width_m > MAX_BUFFER_WIDTH_M:
        raise ValueError(
            f"buffer_width_m must be finite and within (0, {MAX_BUFFER_WIDTH_M}], got {buffer_width_m}"
        )
    if scale <= 0:
        raise ValueError(f"scale must be positive, got {scale}")

    alignment_geom = _coerce_ee_geometry(alignment_or_aoi, name="alignment_or_aoi")
    _validate_india_bounds(alignment_geom, name="alignment_or_aoi")

    if approved_boundary is not None:
        boundary_source = "approved_boundary"
        compliance_boundary = _coerce_ee_geometry(
            approved_boundary, name="approved_boundary"
        )
        _validate_india_bounds(compliance_boundary, name="approved_boundary")
        effective_buffer_m: Optional[float] = None
        boundary_reference = "User-supplied approved project boundary"
    else:
        boundary_source = "buffer_fallback"
        effective_buffer_m = float(buffer_width_m)
        compliance_boundary = alignment_geom.buffer(effective_buffer_m)
        boundary_reference = (
            f"Symmetric {effective_buffer_m:.0f} m buffer fallback around alignment/AOI"
        )

    if isinstance(clearings_image_or_geom, ee.Image):
        if analysis_geometry is not None:
            eval_geom = _coerce_ee_geometry(analysis_geometry, name="analysis_geometry")
            _validate_india_bounds(eval_geom, name="analysis_geometry")
        else:
            # Ensure linear alignments are expanded beyond the fallback boundary so
            # clearings outside the boundary are still captured in totalClearingHa.
            expanded_alignment = alignment_geom.buffer(
                max(float(buffer_width_m) * 2.0, 2000.0)
            )
            eval_geom = compliance_boundary.union(expanded_alignment, maxError=scale)

        clearing_mask = clearings_image_or_geom.select(0).gt(0).unmask(0)
        boundary_fc = ee.FeatureCollection([ee.Feature(compliance_boundary)])
        boundary_raster = ee.Image.constant(0).byte().paint(boundary_fc, 1)

        pixel_ha = ee.Image.pixelArea().divide(10000.0)
        total_img = clearing_mask.multiply(pixel_ha).rename("total")
        inside_img = (
            clearing_mask.And(boundary_raster.eq(1)).multiply(pixel_ha).rename("inside")
        )
        outside_img = (
            clearing_mask.And(boundary_raster.eq(0)).multiply(pixel_ha).rename("outside")
        )

        stats = (
            ee.Image.cat([total_img, inside_img, outside_img])
            .reduceRegion(
                reducer=ee.Reducer.sum(),
                geometry=eval_geom,
                scale=scale,
                maxPixels=1_000_000_000,
                bestEffort=True,
            )
            .getInfo()
            or {}
        )
        total_ha = float(stats.get("total") or 0.0)
        inside_ha = float(stats.get("inside") or 0.0)
        outside_ha = float(stats.get("outside") or 0.0)

    elif _is_vector_input(clearings_image_or_geom):
        clearing_geom = _coerce_ee_geometry(
            clearings_image_or_geom, name="clearings_image_or_geom"
        )
        _validate_india_bounds(clearing_geom, name="clearings_image_or_geom")
        inside_geom = clearing_geom.intersection(compliance_boundary, maxError=1)
        outside_geom = clearing_geom.difference(compliance_boundary, maxError=1)

        stats = ee.Dictionary(
            {
                "total": clearing_geom.area(maxError=1).divide(10000.0),
                "inside": inside_geom.area(maxError=1).divide(10000.0),
                "outside": outside_geom.area(maxError=1).divide(10000.0),
            }
        ).getInfo() or {}

        total_ha = float(stats.get("total") or 0.0)
        inside_ha = float(stats.get("inside") or 0.0)
        outside_ha = float(stats.get("outside") or 0.0)
    else:
        raise TypeError(
            "clearings_image_or_geom must be an ee.Image, ee.Geometry, ee.Feature, "
            "ee.FeatureCollection, or GeoJSON dict"
        )

    outside_pct = (outside_ha / total_ha * 100.0) if total_ha > 0.0 else 0.0

    if total_ha <= 0.0:
        compliance_status = "no_clearing_detected"
    elif outside_ha <= 0.0:
        compliance_status = "within_boundary"
    else:
        compliance_status = "outside_boundary_flagged_for_review"

    return {
        "boundarySource": boundary_source,
        "boundaryReference": boundary_reference,
        "bufferWidthM": effective_buffer_m,
        "totalClearingHa": round(total_ha, 4),
        "insideBoundaryHa": round(inside_ha, 4),
        "outsideBoundaryHa": round(outside_ha, 4),
        "outsidePct": round(outside_pct, 2),
        "areaUnit": "ha",
        "crs": DEFAULT_CRS,
        "resolutionM": scale,
        "complianceStatus": compliance_status,
        "disclaimer": REVIEW_DISCLAIMER,
    }
