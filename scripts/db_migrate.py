#!/usr/bin/env python3
"""
ForestWatch — SQLite to PostgreSQL + PostGIS Migration Utility (Task D1)

Runs in: Local (reads local SQLite cache and applies schema/rows to PostgreSQL via DATABASE_URL;
         no Google Earth Engine calls).

Usage:
    python scripts/db_migrate.py --dry-run
    DATABASE_URL=postgresql://user:pass@host:5432/forestwatch python scripts/db_migrate.py
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "forestwatch.db"
DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "database" / "schema.sql"


@dataclass
class MigrationSummary:
    """Summary of records inspected or migrated from SQLite."""

    states_count: int
    districts_count: int
    metrics_count: int
    invalid_geometries: int
    orphan_districts: int
    duplicate_metric_keys: int


def _import_postgres_driver() -> Tuple[str, Any]:
    """Optionally import psycopg (v3) or psycopg2 (v2) without failing at module import."""
    try:
        import psycopg  # type: ignore[import-not-found]

        return ("psycopg", psycopg)
    except ImportError:
        pass

    try:
        import psycopg2  # type: ignore[import-not-found]

        return ("psycopg2", psycopg2)
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL driver not installed. Install psycopg v3 or psycopg2:\n"
            '  pip install "psycopg[binary]"'
        ) from exc


def _open_sqlite(sqlite_path: Path) -> sqlite3.Connection:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")
    conn = sqlite3.connect(str(sqlite_path))
    conn.row_factory = sqlite3.Row
    return conn


_VALID_GEOM_TYPES = {
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
}


def _is_valid_geojson_obj(parsed: Any) -> bool:
    if not isinstance(parsed, dict):
        return False
    geom_type = parsed.get("type")
    if geom_type == "GeometryCollection":
        geometries = parsed.get("geometries")
        return isinstance(geometries, list) and len(geometries) > 0 and all(
            _is_valid_geojson_obj(g) for g in geometries
        )
    return geom_type in _VALID_GEOM_TYPES and "coordinates" in parsed


def _validate_geojson_str(raw: str) -> bool:
    try:
        parsed = json.loads(raw)
        return _is_valid_geojson_obj(parsed)
    except (json.JSONDecodeError, TypeError):
        return False


def inspect_sqlite(sqlite_path: Path) -> Tuple[MigrationSummary, Dict[str, List[Dict[str, Any]]]]:
    """Read and validate states, districts, and forest_metrics from SQLite."""
    conn = _open_sqlite(sqlite_path)
    try:
        states = [
            dict(r)
            for r in conn.execute(
                "SELECT name, code, geometry, area_ha, created_at, updated_at FROM states ORDER BY name"
            ).fetchall()
        ]
        districts = [
            dict(r)
            for r in conn.execute(
                "SELECT state_name, name, code, geometry, area_ha, created_at, updated_at "
                "FROM districts ORDER BY state_name, name"
            ).fetchall()
        ]

        cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(forest_metrics)").fetchall()
        }
        method_expr = "COALESCE(method, 'dynamic_world')" if "method" in cols else "'dynamic_world'"
        threshold_expr = (
            "COALESCE(tree_cover_threshold, 30)" if "tree_cover_threshold" in cols else "30"
        )

        # Deduplicate deterministically keeping newest row (highest id) if SQLite still has legacy dups
        metrics = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT
                    region_type, region_name, state_name,
                    year_start, year_end, scale_used,
                    {method_expr} AS method,
                    {threshold_expr} AS tree_cover_threshold,
                    forest_area_ha, forest_cover_pct,
                    annual_loss_ha, net_change_ha,
                    COALESCE(trend_data, '[]') AS trend_data,
                    computed_at
                FROM forest_metrics
                WHERE id IN (
                    SELECT MAX(id)
                    FROM forest_metrics
                    GROUP BY
                        region_type, region_name, COALESCE(state_name, ''),
                        year_start, year_end, {method_expr}, {threshold_expr}
                )
                ORDER BY region_type, region_name, state_name, year_start, year_end
                """
            ).fetchall()
        ]

        total_metrics_rows = conn.execute("SELECT COUNT(*) FROM forest_metrics").fetchone()[0]
        dup_count = max(0, int(total_metrics_rows) - len(metrics))

        invalid_geoms = sum(
            1 for row in states + districts if not _validate_geojson_str(row["geometry"])
        )
        state_names = {s["name"] for s in states}
        orphan_districts = sum(1 for d in districts if d["state_name"] not in state_names)

        summary = MigrationSummary(
            states_count=len(states),
            districts_count=len(districts),
            metrics_count=len(metrics),
            invalid_geometries=invalid_geoms,
            orphan_districts=orphan_districts,
            duplicate_metric_keys=dup_count,
        )
        payload = {"states": states, "districts": districts, "metrics": metrics}
        return summary, payload
    finally:
        conn.close()


def run_migration(
    sqlite_path: Path,
    schema_path: Path,
    database_url: Optional[str],
    dry_run: bool = False,
    apply_schema_only: bool = False,
) -> MigrationSummary:
    """Execute or dry-run SQLite -> PostgreSQL/PostGIS migration."""
    if not schema_path.exists():
        raise FileNotFoundError(f"PostGIS schema file not found: {schema_path}")
    schema_sql = schema_path.read_text(encoding="utf-8")

    summary, payload = inspect_sqlite(sqlite_path)

    print("ForestWatch D1 Migration Plan")
    print(f"  SQLite source : {sqlite_path}")
    print(f"  Schema SQL    : {schema_path} ({len(schema_sql)} bytes)")
    print(f"  States        : {summary.states_count}")
    print(f"  Districts     : {summary.districts_count} (orphans: {summary.orphan_districts})")
    print(
        f"  Forest metrics: {summary.metrics_count} unique rows "
        f"(deduplicated: {summary.duplicate_metric_keys})"
    )
    print(f"  Invalid geoms : {summary.invalid_geometries}")

    if summary.invalid_geometries > 0:
        raise ValueError(
            f"Aborting: found {summary.invalid_geometries} invalid GeoJSON geometries in SQLite."
        )

    if dry_run:
        print("Dry-run complete: no changes applied to PostgreSQL.")
        return summary

    if not database_url:
        raise ValueError(
            "DATABASE_URL is required for live migration. "
            "Set DATABASE_URL in environment or pass --database-url, or use --dry-run."
        )

    driver_name, driver = _import_postgres_driver()
    print(f"Connecting to PostgreSQL using {driver_name}...")

    conn = driver.connect(database_url)
    try:
        with conn.cursor() as cur:
            cur.execute(schema_sql)

            if not apply_schema_only:
                for state in payload["states"]:
                    cur.execute(
                        """
                        INSERT INTO states (name, code, geometry, area_ha, created_at, updated_at)
                        VALUES (
                            %s, %s,
                            ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326),
                            %s,
                            COALESCE(%s::timestamptz, NOW()),
                            COALESCE(%s::timestamptz, NOW())
                        )
                        ON CONFLICT (name) DO UPDATE SET
                            code = EXCLUDED.code,
                            geometry = EXCLUDED.geometry,
                            area_ha = EXCLUDED.area_ha,
                            updated_at = NOW()
                        """,
                        (
                            state["name"],
                            state["code"],
                            state["geometry"],
                            state["area_ha"],
                            state["created_at"],
                            state["updated_at"],
                        ),
                    )

                for dist in payload["districts"]:
                    cur.execute(
                        """
                        INSERT INTO districts (
                            state_name, name, code, geometry, area_ha, created_at, updated_at
                        )
                        VALUES (
                            %s, %s, %s,
                            ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326),
                            %s,
                            COALESCE(%s::timestamptz, NOW()),
                            COALESCE(%s::timestamptz, NOW())
                        )
                        ON CONFLICT (state_name, name) DO UPDATE SET
                            code = EXCLUDED.code,
                            geometry = EXCLUDED.geometry,
                            area_ha = EXCLUDED.area_ha,
                            updated_at = NOW()
                        """,
                        (
                            dist["state_name"],
                            dist["name"],
                            dist["code"],
                            dist["geometry"],
                            dist["area_ha"],
                            dist["created_at"],
                            dist["updated_at"],
                        ),
                    )

                for row in payload["metrics"]:
                    cur.execute(
                        """
                        INSERT INTO forest_metrics (
                            region_type, region_name, state_name,
                            year_start, year_end, scale_used,
                            method, tree_cover_threshold,
                            forest_area_ha, forest_cover_pct,
                            annual_loss_ha, net_change_ha,
                            trend_data, computed_at
                        )
                        VALUES (
                            %s, %s, %s,
                            %s, %s, %s,
                            %s, %s,
                            %s, %s,
                            %s, %s,
                            %s::jsonb,
                            COALESCE(%s::timestamptz, NOW())
                        )
                        ON CONFLICT (
                            region_type,
                            region_name,
                            COALESCE(state_name, ''),
                            year_start,
                            year_end,
                            method,
                            tree_cover_threshold
                        ) DO UPDATE SET
                            scale_used = EXCLUDED.scale_used,
                            forest_area_ha = EXCLUDED.forest_area_ha,
                            forest_cover_pct = EXCLUDED.forest_cover_pct,
                            annual_loss_ha = EXCLUDED.annual_loss_ha,
                            net_change_ha = EXCLUDED.net_change_ha,
                            trend_data = EXCLUDED.trend_data,
                            computed_at = EXCLUDED.computed_at
                        """,
                        (
                            row["region_type"],
                            row["region_name"],
                            row["state_name"],
                            row["year_start"],
                            row["year_end"],
                            row["scale_used"],
                            row["method"],
                            row["tree_cover_threshold"],
                            row["forest_area_ha"],
                            row["forest_cover_pct"],
                            row["annual_loss_ha"],
                            row["net_change_ha"],
                            row["trend_data"],
                            row["computed_at"],
                        ),
                    )
        conn.commit()
        print("Migration committed successfully.")
        return summary
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrate ForestWatch SQLite data to PostgreSQL + PostGIS."
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=DEFAULT_SQLITE_PATH,
        help=f"Path to source SQLite DB (default: {DEFAULT_SQLITE_PATH})",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=DEFAULT_SCHEMA_PATH,
        help=f"Path to PostGIS schema SQL (default: {DEFAULT_SCHEMA_PATH})",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="PostgreSQL connection string (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect SQLite source and validate schema without connecting to PostgreSQL.",
    )
    parser.add_argument(
        "--apply-schema-only",
        action="store_true",
        help="Only execute database/schema.sql without migrating SQLite rows.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        run_migration(
            sqlite_path=args.sqlite_path,
            schema_path=args.schema,
            database_url=args.database_url,
            dry_run=args.dry_run,
            apply_schema_only=args.apply_schema_only,
        )
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
