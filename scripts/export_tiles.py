#!/usr/bin/env python3
"""
ForestWatch — Cloud Optimized GeoTIFF (COG) Tile Export Script (Task T1)

Exports Hansen GFC forest cover, annual forest loss, and ecological cost-surface
rasters to Google Cloud Storage as Cloud Optimized GeoTIFFs (COGs) so they can be
served persistently via Cloud CDN / Cloud Storage without GEE map-token expiration.

Runs in: GEE (ee.batch.Export.image.toCloudStorage) + Local (CLI orchestration).

Environment variables:
    EE_PROJECT              Google Earth Engine GCP project ID
    GCS_BUCKET              Target Google Cloud Storage bucket (or FORESTWATCH_TILE_BUCKET)
    GCS_PREFIX              Optional object prefix (default: "forestwatch/cog")
    GOOGLE_APPLICATION_CREDENTIALS  Optional service account JSON path (handled by GEE/Google Auth)

Usage:
    python scripts/export_tiles.py --dry-run --layers all --year 2024
    GCS_BUCKET=my-bucket EE_PROJECT=my-project python scripts/export_tiles.py --layers forest-cover
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

INDIA_BOUNDS = [68.0, 6.0, 98.0, 38.0]  # [west, south, east, north]
SUPPORTED_LAYERS = ("forest-cover", "forest-loss", "cost-surface")


@dataclass(frozen=True)
class ExportSpec:
    """Declarative specification for a single GEE COG export task."""

    layer: str
    description: str
    bucket: str
    file_name_prefix: str
    scale: int
    crs: str
    year: int
    infrastructure_type: str = "road"
    tree_cover_threshold: int = 30
    max_pixels: int = int(1e13)

    @property
    def gcs_uri(self) -> str:
        return f"gs://{self.bucket}/{self.file_name_prefix}.tif"


def _normalize_infrastructure_type(infrastructure_type: str) -> str:
    norm = (infrastructure_type or "").strip().lower()
    if norm in ("rail", "railway"):
        return "rail"
    if norm in ("road", "pipeline", "transmission"):
        return norm
    raise ValueError(
        f"Unsupported infrastructure_type '{infrastructure_type}'. "
        "Choose from ('road', 'rail', 'railway', 'pipeline', 'transmission')."
    )


def build_export_specs(
    layers: List[str],
    bucket: str,
    prefix: str,
    year: int,
    infrastructure_type: str = "road",
    scale_override: Optional[int] = None,
    tree_cover_threshold: int = 30,
) -> List[ExportSpec]:
    """Build deterministic COG export specifications for the requested layers."""
    if year < 2000 or year > 2024:
        raise ValueError(f"year must be between 2000 and 2024, got {year}")
    if "forest-loss" in layers and year < 2001:
        raise ValueError("forest-loss requires year >= 2001")
    norm_infra = _normalize_infrastructure_type(infrastructure_type)

    clean_prefix = prefix.strip("/")
    specs: List[ExportSpec] = []

    for layer in layers:
        if layer == "forest-cover":
            scale = scale_override if scale_override is not None else 30
            specs.append(
                ExportSpec(
                    layer=layer,
                    description=f"fw_cog_forest_cover_{year}_t{tree_cover_threshold}",
                    bucket=bucket,
                    file_name_prefix=f"{clean_prefix}/forest_cover/{year}/forest_cover_{year}",
                    scale=scale,
                    crs="EPSG:4326",
                    year=year,
                    tree_cover_threshold=tree_cover_threshold,
                )
            )
        elif layer == "forest-loss":
            scale = scale_override if scale_override is not None else 30
            specs.append(
                ExportSpec(
                    layer=layer,
                    description=f"fw_cog_forest_loss_{year}_t{tree_cover_threshold}",
                    bucket=bucket,
                    file_name_prefix=f"{clean_prefix}/forest_loss/{year}/forest_loss_{year}",
                    scale=scale,
                    crs="EPSG:4326",
                    year=year,
                    tree_cover_threshold=tree_cover_threshold,
                )
            )
        elif layer == "cost-surface":
            scale = scale_override if scale_override is not None else 100
            specs.append(
                ExportSpec(
                    layer=layer,
                    description=f"fw_cog_cost_surface_{norm_infra}_{year}",
                    bucket=bucket,
                    file_name_prefix=(
                        f"{clean_prefix}/cost_surface/{year}/cost_{norm_infra}_{year}"
                    ),
                    scale=scale,
                    crs="EPSG:4326",
                    year=year,
                    infrastructure_type=norm_infra,
                    tree_cover_threshold=tree_cover_threshold,
                )
            )
        else:
            raise ValueError(f"Unsupported layer: {layer}")

    return specs


def _load_region_geometry(region_geojson: Optional[Path]) -> Any:
    import ee

    if region_geojson is None:
        return ee.Geometry.Rectangle(INDIA_BOUNDS)

    data = json.loads(region_geojson.read_text(encoding="utf-8"))
    if data.get("type") == "FeatureCollection":
        features = data.get("features", [])
        if not features:
            raise ValueError(f"Empty FeatureCollection in {region_geojson}")
        geom = features[0]["geometry"]
    elif data.get("type") == "Feature":
        geom = data["geometry"]
    else:
        geom = data
    return ee.Geometry(geom)


def _build_ee_image(spec: ExportSpec, region: Any) -> Any:
    """Construct the GEE ee.Image for a given ExportSpec using existing pipeline modules."""
    from cost_surface import create_composite_cost_surface, create_slope_cost_surface
    from metrics_hansen import get_annual_loss_mask, get_forest_mask_year

    if spec.layer == "forest-cover":
        return (
            get_forest_mask_year(
                year=spec.year,
                region=region,
                tree_cover_threshold=spec.tree_cover_threshold,
            )
            .toByte()
            .clip(region)
        )
    if spec.layer == "forest-loss":
        return (
            get_annual_loss_mask(
                year=spec.year,
                region=region,
                tree_cover_threshold=spec.tree_cover_threshold,
            )
            .toByte()
            .clip(region)
        )
    if spec.layer == "cost-surface":
        infra = _normalize_infrastructure_type(spec.infrastructure_type)
        cost = create_composite_cost_surface(spec.year, region=region)
        if infra == "rail":
            slope_cost = create_slope_cost_surface(region=region, max_slope_cost=15.0)
            cost = cost.add(slope_cost.multiply(0.5))
        return cost.toFloat().clip(region)

    raise ValueError(f"Unsupported layer: {spec.layer}")


def _wait_for_tasks(tasks: List[Any], poll_interval_s: int = 15) -> None:
    """Poll running GEE export tasks until all reach a terminal state."""
    pending = list(tasks)
    terminal = {"COMPLETED", "FAILED", "CANCELLED"}
    while pending:
        still_running = []
        for task in pending:
            status = task.status()
            state = status.get("state", "UNKNOWN")
            desc = status.get("description", "")
            if state in terminal:
                print(f"  Task {desc}: {state}")
                if state == "FAILED":
                    print(f"    Error: {status.get('error_message', 'unknown')}")
            else:
                still_running.append(task)
        pending = still_running
        if pending:
            time.sleep(poll_interval_s)


def run_exports(
    specs: List[ExportSpec],
    ee_project: Optional[str],
    region_geojson: Optional[Path] = None,
    dry_run: bool = False,
    wait: bool = False,
) -> List[Dict[str, Any]]:
    """Print dry-run plan or submit GEE Batch Export.image.toCloudStorage COG tasks."""
    print("ForestWatch COG Tile Export Plan")
    print(f"  EE Project : {ee_project or '(not set)'}")
    print(f"  Region     : {region_geojson if region_geojson else f'India bounds {INDIA_BOUNDS}'}")
    print(f"  Task count : {len(specs)}")

    results: List[Dict[str, Any]] = []
    for spec in specs:
        entry = {
            "layer": spec.layer,
            "description": spec.description,
            "gcs_uri": spec.gcs_uri,
            "scale_m": spec.scale,
            "crs": spec.crs,
            "cloud_optimized": True,
            "status": "dry_run" if dry_run else "pending",
        }
        print(
            f"  - [{spec.layer}] -> {spec.gcs_uri} "
            f"(scale={spec.scale}m, crs={spec.crs}, COG=True)"
        )
        results.append(entry)

    if dry_run:
        print("Dry-run complete: no GEE export tasks submitted.")
        return results

    if not ee_project:
        raise ValueError(
            "EE_PROJECT is required for live GEE export. "
            "Set EE_PROJECT in env or pass --project, or use --dry-run."
        )
    if not specs or not specs[0].bucket:
        raise ValueError(
            "GCS_BUCKET (or FORESTWATCH_TILE_BUCKET) is required for live export. "
            "Set it in env or pass --bucket, or use --dry-run."
        )

    import ee

    ee.Initialize(project=ee_project)
    region = _load_region_geometry(region_geojson)

    started_tasks: List[Any] = []
    for idx, spec in enumerate(specs):
        image = _build_ee_image(spec, region)
        task = ee.batch.Export.image.toCloudStorage(
            image=image,
            description=spec.description,
            bucket=spec.bucket,
            fileNamePrefix=spec.file_name_prefix,
            region=region,
            scale=spec.scale,
            crs=spec.crs,
            maxPixels=spec.max_pixels,
            fileFormat="GeoTIFF",
            formatOptions={"cloudOptimized": True},
        )
        task.start()
        started_tasks.append(task)
        results[idx]["status"] = "started"
        results[idx]["task_id"] = task.id
        print(f"  Started GEE task {task.id}: {spec.description}")

    if wait and started_tasks:
        print("Waiting for GEE export tasks to finish...")
        _wait_for_tasks(started_tasks)

    return results


def parse_layers(raw_layers: List[str]) -> List[str]:
    if "all" in raw_layers:
        return list(SUPPORTED_LAYERS)
    deduped: List[str] = []
    for layer in raw_layers:
        if layer not in SUPPORTED_LAYERS:
            raise ValueError(f"Unsupported layer '{layer}'. Choose from {SUPPORTED_LAYERS} or 'all'.")
        if layer not in deduped:
            deduped.append(layer)
    return deduped


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export ForestWatch rasters to Cloud Optimized GeoTIFFs in GCS via GEE."
    )
    parser.add_argument(
        "--layers",
        nargs="+",
        default=["all"],
        choices=[*SUPPORTED_LAYERS, "all"],
        help="Layers to export (default: all).",
    )
    parser.add_argument("--year", type=int, default=2024, help="Target year (2000-2024).")
    parser.add_argument(
        "--infrastructure-type",
        default="road",
        choices=["road", "rail", "pipeline", "transmission"],
        help="Infrastructure type for cost-surface export (default: road).",
    )
    parser.add_argument(
        "--tree-cover-threshold",
        type=int,
        default=30,
        help="Hansen treeCover2000 percent threshold (default: 30).",
    )
    parser.add_argument(
        "--scale",
        type=int,
        default=None,
        help="Override export pixel scale in meters (defaults: 30m Hansen, 100m cost-surface).",
    )
    parser.add_argument(
        "--bucket",
        default=os.environ.get("GCS_BUCKET") or os.environ.get("FORESTWATCH_TILE_BUCKET", ""),
        help="Destination GCS bucket (defaults to GCS_BUCKET or FORESTWATCH_TILE_BUCKET env var).",
    )
    parser.add_argument(
        "--prefix",
        default=os.environ.get("GCS_PREFIX", "forestwatch/cog"),
        help="GCS key prefix (default: forestwatch/cog).",
    )
    parser.add_argument(
        "--project",
        default=os.environ.get("EE_PROJECT"),
        help="GEE GCP project ID (defaults to EE_PROJECT env var).",
    )
    parser.add_argument(
        "--region-geojson",
        type=Path,
        default=None,
        help="Optional GeoJSON file defining export AOI (defaults to India bounds).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print export plan without initializing GEE or submitting tasks.",
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help="Wait for submitted GEE export tasks to complete.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        layers = parse_layers(args.layers)
        bucket = args.bucket or ("<GCS_BUCKET>" if args.dry_run else "")
        specs = build_export_specs(
            layers=layers,
            bucket=bucket,
            prefix=args.prefix,
            year=args.year,
            infrastructure_type=args.infrastructure_type,
            scale_override=args.scale,
            tree_cover_threshold=args.tree_cover_threshold,
        )
        run_exports(
            specs=specs,
            ee_project=args.project,
            region_geojson=args.region_geojson,
            dry_run=args.dry_run,
            wait=args.wait,
        )
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
