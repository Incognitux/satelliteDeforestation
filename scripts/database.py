"""
ForestWatch — Database Module
SQLite storage for pre-computed forest metrics and administrative boundaries.

Runs in: Local (SQLite persistence & in-memory read cache; no GEE calls).
"""

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, cast

# Database path
DB_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
DB_PATH = os.environ.get("FORESTWATCH_DB_PATH") or os.path.join(DB_DIR, "forestwatch.db")

# Ensure database directory exists (supports custom FORESTWATCH_DB_PATH)
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)

# Thread-safe in-memory caches for fast boundary reads (<5ms)
_cache_lock = threading.RLock()
_states_cache: Optional[List[Dict[str, Any]]] = None
_districts_cache: Dict[str, List[Dict[str, Any]]] = {}

_METRICS_CONFLICT_TARGET = (
    "region_type, region_name, COALESCE(state_name, ''), "
    "year_start, year_end, COALESCE(method, 'dynamic_world'), "
    "COALESCE(tree_cover_threshold, 30)"
)


def invalidate_region_cache(state_name: Optional[str] = None) -> None:
    """Invalidate in-memory boundary caches."""
    global _states_cache
    with _cache_lock:
        if state_name is None:
            _states_cache = None
            _districts_cache.clear()
        else:
            _districts_cache.pop(state_name, None)


def get_connection() -> sqlite3.Connection:
    """Get a database connection configured with WAL mode and row factory."""
    conn = sqlite3.connect(DB_PATH, timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _migrate_forest_metrics_table(conn: sqlite3.Connection) -> None:
    """Safely add method/threshold columns, deduplicate rows, and replace legacy UNIQUE index."""
    existing_cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(forest_metrics)").fetchall()
    }

    if "method" not in existing_cols:
        conn.execute(
            "ALTER TABLE forest_metrics ADD COLUMN method TEXT NOT NULL DEFAULT 'dynamic_world'"
        )
    if "tree_cover_threshold" not in existing_cols:
        conn.execute(
            "ALTER TABLE forest_metrics ADD COLUMN tree_cover_threshold INTEGER NOT NULL DEFAULT 30"
        )

    conn.execute(
        "UPDATE forest_metrics SET method = 'dynamic_world' WHERE method IS NULL"
    )
    conn.execute(
        "UPDATE forest_metrics SET tree_cover_threshold = 30 WHERE tree_cover_threshold IS NULL"
    )

    has_legacy_autoindex = (
        conn.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'index' AND name = 'sqlite_autoindex_forest_metrics_1'
            """
        ).fetchone()
        is not None
    )

    if has_legacy_autoindex:
        # Rebuild table without the legacy NULL-blind UNIQUE constraint so
        # normalized uniqueness (including method + threshold) can be enforced.
        conn.executescript("""
            CREATE TABLE forest_metrics_migrated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                region_type TEXT NOT NULL,
                region_name TEXT NOT NULL,
                state_name TEXT,
                year_start INTEGER NOT NULL,
                year_end INTEGER NOT NULL,
                scale_used INTEGER NOT NULL,
                method TEXT NOT NULL DEFAULT 'dynamic_world',
                tree_cover_threshold INTEGER NOT NULL DEFAULT 30,
                forest_area_ha REAL,
                forest_cover_pct REAL,
                annual_loss_ha REAL,
                net_change_ha REAL,
                trend_data TEXT,
                computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            INSERT INTO forest_metrics_migrated (
                id, region_type, region_name, state_name,
                year_start, year_end, scale_used,
                method, tree_cover_threshold,
                forest_area_ha, forest_cover_pct,
                annual_loss_ha, net_change_ha,
                trend_data, computed_at
            )
            SELECT
                id, region_type, region_name, state_name,
                year_start, year_end, scale_used,
                COALESCE(method, 'dynamic_world'),
                COALESCE(tree_cover_threshold, 30),
                forest_area_ha, forest_cover_pct,
                annual_loss_ha, net_change_ha,
                trend_data, computed_at
            FROM forest_metrics
            WHERE id IN (
                SELECT MAX(id)
                FROM forest_metrics
                GROUP BY
                    region_type,
                    region_name,
                    COALESCE(state_name, ''),
                    year_start,
                    year_end,
                    COALESCE(method, 'dynamic_world'),
                    COALESCE(tree_cover_threshold, 30)
            );

            DROP TABLE forest_metrics;
            ALTER TABLE forest_metrics_migrated RENAME TO forest_metrics;
        """)
    else:
        conn.execute("""
            DELETE FROM forest_metrics
            WHERE id NOT IN (
                SELECT MAX(id)
                FROM forest_metrics
                GROUP BY
                    region_type,
                    region_name,
                    COALESCE(state_name, ''),
                    year_start,
                    year_end,
                    COALESCE(method, 'dynamic_world'),
                    COALESCE(tree_cover_threshold, 30)
            )
        """)


def init_db() -> None:
    """Initialize database schema and apply idempotent migrations."""
    conn = get_connection()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS states (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                code TEXT,
                geometry TEXT NOT NULL,  -- GeoJSON
                area_ha REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS districts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                state_name TEXT NOT NULL,
                name TEXT NOT NULL,
                code TEXT,
                geometry TEXT NOT NULL,  -- GeoJSON
                area_ha REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(state_name, name)
            );

            CREATE TABLE IF NOT EXISTS forest_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                region_type TEXT NOT NULL,  -- 'state' or 'district'
                region_name TEXT NOT NULL,
                state_name TEXT,  -- for districts
                year_start INTEGER NOT NULL,
                year_end INTEGER NOT NULL,
                scale_used INTEGER NOT NULL,
                method TEXT NOT NULL DEFAULT 'dynamic_world',
                tree_cover_threshold INTEGER NOT NULL DEFAULT 30,
                forest_area_ha REAL,
                forest_cover_pct REAL,
                annual_loss_ha REAL,
                net_change_ha REAL,
                trend_data TEXT,  -- JSON array
                computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        _migrate_forest_metrics_table(conn)

        conn.executescript(f"""
            CREATE INDEX IF NOT EXISTS idx_metrics_state
                ON forest_metrics(region_type, region_name, state_name);
            CREATE INDEX IF NOT EXISTS idx_metrics_year_range
                ON forest_metrics(year_start, year_end);
            CREATE INDEX IF NOT EXISTS idx_metrics_method
                ON forest_metrics(method, tree_cover_threshold);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_metrics_unique_norm
                ON forest_metrics({_METRICS_CONFLICT_TARGET});
        """)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def db_cursor() -> Iterator[sqlite3.Cursor]:
    """Context manager for database operations."""
    conn = get_connection()
    try:
        yield conn.cursor()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _serialize_geometry(geometry: Any) -> str:
    """Serialize geometry dict to JSON string if not already serialized."""
    return geometry if isinstance(geometry, str) else json.dumps(geometry)


# ============================================
# State/District CRUD
# ============================================


def upsert_state(
    name: str, code: str, geometry: Dict[str, Any], area_ha: Optional[float] = None
) -> None:
    """Insert or update a state."""
    with db_cursor() as cur:
        cur.execute(
            """
            INSERT INTO states (name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
            """,
            (name, code, _serialize_geometry(geometry), area_ha),
        )
    with _cache_lock:
        global _states_cache
        _states_cache = None


def upsert_states_bulk(states: List[Dict[str, Any]]) -> int:
    """Insert or update multiple states in a single transaction."""
    if not states:
        return 0
    rows = [
        (
            s["name"],
            s.get("code", ""),
            _serialize_geometry(s["geometry"]),
            s.get("area_ha"),
        )
        for s in states
    ]
    with db_cursor() as cur:
        cur.executemany(
            """
            INSERT INTO states (name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
            """,
            rows,
        )
    with _cache_lock:
        global _states_cache
        _states_cache = None
    return len(rows)


def upsert_district(
    state_name: str,
    name: str,
    code: str,
    geometry: Dict[str, Any],
    area_ha: Optional[float] = None,
) -> None:
    """Insert or update a district."""
    with db_cursor() as cur:
        cur.execute(
            """
            INSERT INTO districts (state_name, name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_name, name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
            """,
            (state_name, name, code, _serialize_geometry(geometry), area_ha),
        )
    with _cache_lock:
        _districts_cache.pop(state_name, None)


def upsert_districts_bulk(districts: List[Dict[str, Any]]) -> int:
    """Insert or update multiple districts in a single transaction.

    Each item must contain 'state_name', 'name', 'geometry', and optional 'code'/'area_ha'.
    """
    if not districts:
        return 0
    rows = [
        (
            d["state_name"],
            d["name"],
            d.get("code", ""),
            _serialize_geometry(d["geometry"]),
            d.get("area_ha"),
        )
        for d in districts
    ]
    affected_states = {d["state_name"] for d in districts}
    with db_cursor() as cur:
        cur.executemany(
            """
            INSERT INTO districts (state_name, name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_name, name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
            """,
            rows,
        )
    with _cache_lock:
        for state_name in affected_states:
            _districts_cache.pop(state_name, None)
    return len(rows)


def get_all_states() -> List[Dict[str, Any]]:
    """Get all states with geometry (served from thread-safe in-memory cache)."""
    global _states_cache
    with _cache_lock:
        if _states_cache is not None:
            return [dict(row) for row in _states_cache]

    with db_cursor() as cur:
        cur.execute("SELECT name, code, geometry, area_ha FROM states ORDER BY name")
        rows = [dict(row) for row in cur.fetchall()]

    with _cache_lock:
        _states_cache = rows
        return [dict(row) for row in _states_cache]


def get_districts_for_state(state_name: str) -> List[Dict[str, Any]]:
    """Get all districts for a state (served from thread-safe in-memory cache)."""
    with _cache_lock:
        cached = _districts_cache.get(state_name)
        if cached is not None:
            return [dict(row) for row in cached]

    with db_cursor() as cur:
        cur.execute(
            """
            SELECT name, code, geometry, area_ha
            FROM districts
            WHERE state_name = ?
            ORDER BY name
            """,
            (state_name,),
        )
        rows = [dict(row) for row in cur.fetchall()]

    with _cache_lock:
        _districts_cache[state_name] = rows
        return [dict(row) for row in rows]


def get_state_geometry(state_name: str) -> Optional[Dict[str, Any]]:
    """Get geometry for a state."""
    with _cache_lock:
        if _states_cache is not None:
            for row in _states_cache:
                if row["name"] == state_name:
                    return cast(Dict[str, Any], json.loads(row["geometry"]))

    with db_cursor() as cur:
        cur.execute("SELECT geometry FROM states WHERE name = ?", (state_name,))
        row = cur.fetchone()
        return cast(Dict[str, Any], json.loads(row["geometry"])) if row else None


def get_district_geometry(state_name: str, district_name: str) -> Optional[Dict[str, Any]]:
    """Get geometry for a district."""
    with _cache_lock:
        cached = _districts_cache.get(state_name)
        if cached is not None:
            for row in cached:
                if row["name"] == district_name:
                    return cast(Dict[str, Any], json.loads(row["geometry"]))

    with db_cursor() as cur:
        cur.execute(
            """
            SELECT geometry FROM districts
            WHERE state_name = ? AND name = ?
            """,
            (state_name, district_name),
        )
        row = cur.fetchone()
        return cast(Dict[str, Any], json.loads(row["geometry"])) if row else None


# ============================================
# Forest Metrics CRUD
# ============================================


def upsert_metrics(
    region_type: str,
    region_name: str,
    year_start: int,
    year_end: int,
    scale_used: int,
    metrics: Dict[str, Any],
    state_name: Optional[str] = None,
    method: Optional[str] = None,
    tree_cover_threshold: Optional[int] = None,
) -> None:
    """Insert or update forest metrics, keyed cleanly by region, years, method, and threshold."""
    resolved_method = method or metrics.get("method") or "dynamic_world"
    resolved_threshold = (
        tree_cover_threshold
        if tree_cover_threshold is not None
        else metrics.get("treeCoverThreshold", 30)
    )
    trend_json = json.dumps(metrics.get("trendData", []))
    with db_cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO forest_metrics (
                region_type, region_name, state_name,
                year_start, year_end, scale_used,
                method, tree_cover_threshold,
                forest_area_ha, forest_cover_pct,
                annual_loss_ha, net_change_ha,
                trend_data, computed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT({_METRICS_CONFLICT_TARGET}) DO UPDATE SET
                scale_used = excluded.scale_used,
                forest_area_ha = excluded.forest_area_ha,
                forest_cover_pct = excluded.forest_cover_pct,
                annual_loss_ha = excluded.annual_loss_ha,
                net_change_ha = excluded.net_change_ha,
                trend_data = excluded.trend_data,
                computed_at = CURRENT_TIMESTAMP
            """,
            (
                region_type,
                region_name,
                state_name,
                year_start,
                year_end,
                scale_used,
                resolved_method,
                resolved_threshold,
                metrics.get("forestAreaHa"),
                metrics.get("forestCoverPct"),
                metrics.get("annualLossHa"),
                metrics.get("netChangeHa"),
                trend_json,
            ),
        )


def get_metrics(
    region_type: str,
    region_name: str,
    year_start: int = 2015,
    year_end: int = 2024,
    state_name: Optional[str] = None,
    method: Optional[str] = None,
    tree_cover_threshold: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Get pre-computed metrics from database."""
    query = """
        SELECT * FROM forest_metrics
        WHERE region_type = ? AND region_name = ?
          AND year_start = ? AND year_end = ?
          AND state_name IS ?
    """
    params: List[Any] = [region_type, region_name, year_start, year_end, state_name]

    if method is not None:
        query += " AND COALESCE(method, 'dynamic_world') = ?"
        params.append(method)
    if tree_cover_threshold is not None:
        query += " AND COALESCE(tree_cover_threshold, 30) = ?"
        params.append(tree_cover_threshold)

    query += " ORDER BY computed_at DESC, id DESC LIMIT 1"

    with db_cursor() as cur:
        cur.execute(query, params)
        row = cur.fetchone()
        if not row:
            return None

        return {
            "forestAreaHa": row["forest_area_ha"],
            "forestCoverPct": row["forest_cover_pct"],
            "annualLossHa": row["annual_loss_ha"],
            "netChangeHa": row["net_change_ha"],
            "trendData": json.loads(row["trend_data"]) if row["trend_data"] else [],
            "scaleUsed": row["scale_used"],
            "method": row["method"],
            "treeCoverThreshold": row["tree_cover_threshold"],
            "fromCache": True,
            "computedAt": row["computed_at"],
        }


def get_district_metrics_map(
    state_name: str,
    year_start: int = 2015,
    year_end: int = 2024,
    preferred_method: str = "hansen_gfc",
    tree_cover_threshold: int = 30,
) -> Dict[str, Dict[str, Any]]:
    """Fetch cached tooltip metrics for all districts in a state in a single query."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT region_name, forest_area_ha, forest_cover_pct,
                   COALESCE(method, 'dynamic_world') AS method,
                   COALESCE(tree_cover_threshold, 30) AS threshold
            FROM forest_metrics
            WHERE region_type = 'district'
              AND state_name IS ?
              AND year_start = ?
              AND year_end = ?
            ORDER BY
                CASE WHEN COALESCE(method, 'dynamic_world') = ?
                          AND COALESCE(tree_cover_threshold, 30) = ?
                     THEN 0 ELSE 1 END,
                computed_at DESC,
                id DESC
            """,
            (state_name, year_start, year_end, preferred_method, tree_cover_threshold),
        )
        results: Dict[str, Dict[str, Any]] = {}
        for row in cur.fetchall():
            name = row["region_name"]
            if name in results:
                continue
            results[name] = {
                "forestAreaHa": row["forest_area_ha"],
                "forestCoverPct": row["forest_cover_pct"],
            }
        return results


def get_metrics_stats() -> Dict[str, int]:
    """Get cache statistics."""
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) as total FROM forest_metrics")
        row = cur.fetchone()
        total = int(row["total"]) if row is not None else 0
        cur.execute("""
            SELECT region_type, COUNT(*) as count
            FROM forest_metrics
            GROUP BY region_type
        """)
        by_type = {str(r["region_type"]): int(r["count"]) for r in cur.fetchall()}
        return {"total": total, **by_type}


# Initialize on import
init_db()
